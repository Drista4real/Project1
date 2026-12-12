"""Standalone Streamlit demo for text, voice and receipt ingestion."""

from __future__ import annotations

import asyncio
import hashlib
import logging
import sys
from pathlib import Path
from time import perf_counter
from typing import TYPE_CHECKING, Any

import streamlit as st

ROOT = Path(__file__).resolve().parents[1]
BACKEND = ROOT / "backend"
# Streamlit prepends frontend/ again on reruns. Keep backend/app ahead of this
# script, otherwise importing "app" can resolve to frontend/app.py itself.
for directory in (ROOT, BACKEND):
    directory_name = str(directory)
    while directory_name in sys.path:
        sys.path.remove(directory_name)
    sys.path.insert(0, directory_name)

if TYPE_CHECKING:
    from app.domain.interfaces.classifier_interface import ITransactionClassifier
    from app.infrastructure.ai.edge_asr.normalizer import (
        VietnameseFinancialSlangNormalizer,
    )
    from app.infrastructure.ai.edge_asr.recognizer import SherpaOnnxRecognizer

logger = logging.getLogger(__name__)
HANDLED_ERRORS = (ImportError, OSError, ValueError, RuntimeError)


def money(value: float | int | None) -> str:
    """Format an existing VND amount without changing model calculations."""
    return "Chưa xác định" if value is None else f"{value:,.0f} ₫".replace(",", ".")


@st.cache_resource(show_spinner=False)
def classifier() -> ITransactionClassifier:
    """Reuse the backend runtime instead of loading a second classifier."""
    from app.infrastructure.ai.classifier.runtime import local_classifier

    runtime = local_classifier()
    if runtime is None:
        raise RuntimeError("Local classifier unavailable")
    return runtime


@st.cache_resource(show_spinner=False)
def normalizer() -> VietnameseFinancialSlangNormalizer:
    """Reuse the offline money normalizer."""
    from app.infrastructure.ai.edge_asr.normalizer import (
        VietnameseFinancialSlangNormalizer,
    )

    return VietnameseFinancialSlangNormalizer()


@st.cache_resource(show_spinner=False)
def recognizer(mock_mode: bool = False) -> SherpaOnnxRecognizer:
    """Reuse the offline recognizer and expose missing-model mock status."""
    from app.infrastructure.ai.edge_asr.recognizer import SherpaOnnxRecognizer

    return SherpaOnnxRecognizer(mock_mode=mock_mode)


def friendly_error(context: str, exc: Exception) -> None:
    """Display actionable errors without exposing stack traces or credentials."""
    logger.warning("%s failed (%s)", context, type(exc).__name__)
    provider = "Qwen" if context == "Đọc hóa đơn" else "Gemini"
    cloud_errors = {
        "timeout": "Gemini phản hồi quá chậm. Hãy thử lại hoặc dùng ảnh nhỏ hơn.",
        "auth": "Gemini từ chối API key hoặc quyền truy cập. Kiểm tra key đã cấu hình.",
        "quota": (
            "Gemini đã hết quota hoặc đang giới hạn lượt gọi. "
            "Kiểm tra hạn mức API rồi thử lại."
        ),
        "network": "Không kết nối được Gemini. Kiểm tra mạng rồi thử lại.",
        "unavailable": (
            "Gemini đang tạm quá tải hoặc chưa phục vụ được. Hãy thử lại sau."
        ),
        "request": (
            "Gemini từ chối định dạng yêu cầu. Cần kiểm tra cấu hình trích xuất."
        ),
        "model": "Model Gemini được cấu hình chưa khả dụng với API key này.",
        "validation": (
            "Gemini trả dữ liệu hóa đơn chưa hợp lệ về cấu trúc hoặc giá trị. "
            "Hãy thử đọc lại; nếu lỗi vẫn còn, cần kiểm tra phản hồi của model."
        ),
        "truncated": "Gemini trả phản hồi bị cắt trước khi hoàn thành hóa đơn.",
        "configuration": "Chưa cấu hình Gemini khả dụng; kiểm tra API key và model.",
        "budget": "Đã dùng hết ngân sách fallback cho lần phân tích này.",
    }
    reason = getattr(exc, "reason", None)
    if reason in cloud_errors:
        st.error(f"{context}: {cloud_errors[reason].replace('Gemini', provider)}")
        details = getattr(exc, "validation_details", ())
        if details:
            st.caption("Chi tiết: " + "; ".join(details))
        return
    if isinstance(exc, ImportError):
        st.error(
            f"{context}: thiếu thư viện. "
            "Cài frontend/requirements-demo.txt rồi chạy lại."
        )
    elif isinstance(exc, FileNotFoundError):
        st.error(
            f"{context}: chưa có dữ liệu hoặc trọng số cần thiết. "
            "Sinh dữ liệu và huấn luyện model trước khi thử."
        )
    elif isinstance(exc, ValueError):
        st.error(
            f"{context}: dữ liệu chưa hợp lệ. Kiểm tra nội dung và định dạng file."
        )
    else:
        st.error(
            f"{context}: model chưa sẵn sàng hoặc dịch vụ phản hồi lỗi. "
            "Thử lại sau hoặc dùng mẫu Mock."
        )


def classify_text(text: str) -> dict[str, Any]:
    """Run standalone Model 1 with automatic real Gemini category fallback."""
    from frontend.demo_pipeline import DemoPipeline

    return asyncio.run(
        DemoPipeline(
            classifier, gemini_api_key=st.session_state.get("gemini_api_key") or None
        ).text(text)
    )


def show_classification(result: dict[str, Any]) -> None:
    """Render genuine model provenance and unresolved review warnings."""
    try:
        from app.infrastructure.config.settings import get_settings

        settings = get_settings()
    except HANDLED_ERRORS as exc:
        friendly_error("Hiển thị phân loại", exc)
        return
    model_name = (
        "PhoBERT + LoRA"
        if settings.classifier_backend == "lora"
        else "PhoBERT + LightGBM"
    )
    device = (
        settings.classifier_device if settings.classifier_backend == "lora" else "cpu"
    )
    st.caption(f"{model_name} · {device}")
    st.write("**Văn bản chuẩn hóa:**", result["text"])
    columns = st.columns(4)
    columns[0].metric("Số tiền", money(result["amount"]))
    columns[1].metric("Danh mục", result["category"] or "Chưa xác định")
    columns[2].metric("Tin cậy P", f"{result['confidence']:.1%}")
    columns[3].metric("Latency", f"{result['latency']:.1f} ms")
    if result["source"] == "LOCAL" and result["confidence"] >= 0.8:
        st.success("LOCAL · P ≥ 0,8")
    elif result["source"] == "GEMINI":
        st.success("GEMINI · đã gọi fallback phân loại văn bản")
    else:
        st.warning("Danh mục tạm thời hoặc chưa xác định; cần kiểm tra.")
    if result.get("extraction_source") == "GEMINI_AUDIO":
        st.caption("Phiên âm: Gemini từ audio gốc · Phân loại: " + result["source"])
    for warning in result.get("warnings", []):
        st.warning(warning)
    if result["amount"] is None:
        st.info("Chưa nhận diện được số tiền. Bổ sung đơn vị như k, cành hoặc triệu.")
    if result.get("mock"):
        st.warning(
            "MOCK ASR · phiên âm giả lập, không phải kết quả nhận diện file audio."
        )
    if result.get("timings_ms"):
        with st.expander("Thời gian từng bước"):
            st.json(result["timings_ms"])
    st.caption("Latency gồm tải model nếu chưa cache, xử lý cục bộ và fallback nếu có.")


async def extract_image(
    image: bytes, mime_type: str, mock: bool = False, api_key: str | None = None
) -> dict[str, Any]:
    """Run demo-only Qwen-to-Gemini image recovery in one event loop."""
    from frontend.demo_pipeline import DemoPipeline

    return await DemoPipeline(
        classifier, gemini_api_key=st.session_state.get("gemini_api_key") or None
    ).image(image, mime_type, mock=mock, qwen_api_key=api_key)


def ingestion_screen() -> None:
    """Render text, WAV/M4A/MP3 voice and receipt workflows with saved results."""
    st.subheader("Ghi chép nhanh, xem AI hiểu gì")
    with st.expander("Chuẩn bị model & đo thời gian"):
        st.caption(
            "Chữ và giọng nói dùng chung classifier. Chuẩn bị model trước khi demo "
            "để tách thời gian khởi tạo khỏi thời gian phân tích. Không gọi cloud."
        )
        if st.button("Nạp sẵn model 1 + 3", key="warmup_models"):
            from app.infrastructure.ai.classifier.runtime import warmup_classifier

            with st.spinner("Đang chuẩn bị model cục bộ…"):
                report = warmup_classifier()
                started = perf_counter()
                try:
                    engine = recognizer()
                    asr_status = (
                        "MOCK" if engine.is_mock else "ready (chưa giải mã audio)"
                    )
                except HANDLED_ERRORS as exc:
                    asr_status = "unavailable"
                    friendly_error("Chuẩn bị giọng nói", exc)
                st.session_state["model_preparation"] = {
                    **report,
                    "asr_status": asr_status,
                    "asr_acquire_ms": (perf_counter() - started) * 1000,
                }
        if report := st.session_state.get("model_preparation"):
            st.json(report)
        st.caption(
            "load_ms gồm import và nạp classifier; warmup_ms là lượt chạy mẫu. "
            "Khởi động lại tiến trình để đo lại lần nạp đầu tiên."
        )
    text_tab, voice_tab, receipt_tab = st.tabs(["Văn bản", "Giọng nói", "Hóa đơn"])
    with text_tab:
        text = st.text_input(
            "Nội dung giao dịch", placeholder="cơm sườn 35k", key="transaction_text"
        )
        st.caption("Thử: highland 55 cành · tiền trọ 3 củ rưỡi · mua áo 2 loét")
        if st.button("Phân tích Text", type="primary", key="analyze_text"):
            st.session_state.pop("text_result", None)
            if not text.strip():
                st.info("Nhập nội dung giao dịch để phân tích.")
            else:
                try:
                    with st.spinner("Đang phân tích giao dịch…"):
                        st.session_state["text_result"] = classify_text(text)
                        st.session_state["text_result"]["raw_input"] = text
                except HANDLED_ERRORS as exc:
                    friendly_error("Phân tích văn bản", exc)
        if (
            "text_result" in st.session_state
            and st.session_state["text_result"].get("raw_input") == text
        ):
            show_classification(st.session_state["text_result"])
    with voice_tab:
        audio = st.file_uploader(
            "Tải âm thanh (WAV, M4A, MP3)",
            type=["wav", "m4a", "mp3"],
            key="voice_file",
        )
        if audio is not None:
            st.audio(audio.getvalue(), format=audio.type or "audio/wav")
        st.caption(
            "WAV PCM16, M4A hoặc MP3, tối đa 60 giây và 8 MiB. "
            "ASR lỗi sẽ tự dùng Gemini."
        )
        analyze, quick = st.columns(2)
        run_audio = analyze.button("Phân tích Voice", key="analyze_voice")
        run_mock = quick.button("Test phiên âm mẫu (MOCK)", key="quick_voice")
        if st.button("Nạp lại model ASR", key="reload_asr"):
            recognizer.clear()
            st.session_state.pop("voice_result", None)
            st.info("Đã xóa cache ASR. Bấm Phân tích Voice để kiểm tra model mới.")
        if run_audio or run_mock:
            st.session_state.pop("voice_result", None)
            try:
                with st.spinner("Đang phiên âm và phân loại…"):
                    if run_audio and audio is None:
                        st.info("Chọn file âm thanh trước khi phân tích.")
                    else:
                        from frontend.demo_pipeline import DemoPipeline

                        st.session_state["voice_result"] = asyncio.run(
                            DemoPipeline(
                                classifier,
                                recognizer=recognizer,
                                gemini_api_key=st.session_state.get("gemini_api_key")
                                or None,
                            ).voice(
                                audio.getvalue()
                                if run_audio and audio is not None
                                else b"mock-audio",
                                mock=run_mock,
                            )
                        )
                        st.session_state["voice_result"]["input_id"] = (
                            "MOCK"
                            if run_mock
                            else hashlib.sha256(audio.getvalue()).hexdigest()
                        )
            except HANDLED_ERRORS as exc:
                friendly_error("Phân tích giọng nói", exc)
        if "voice_result" in st.session_state and (
            st.session_state["voice_result"].get("input_id") == "MOCK"
            or (
                audio is not None
                and st.session_state["voice_result"].get("input_id")
                == hashlib.sha256(audio.getvalue()).hexdigest()
            )
        ):
            show_classification(st.session_state["voice_result"])
    with receipt_tab:
        image = st.file_uploader(
            "Tải ảnh hóa đơn", type=["jpg", "jpeg", "png", "webp"], key="receipt_file"
        )
        if image is not None:
            try:
                st.image(image.getvalue(), width=360)
            except (OSError, ValueError):
                st.warning("Ảnh chưa đọc được; hãy chọn ảnh JPEG hoặc PNG hợp lệ.")
        analyze, quick = st.columns(2)
        run_image = analyze.button("Đọc hóa đơn", key="analyze_receipt")
        run_mock = quick.button("Test hóa đơn mẫu (MOCK)", key="quick_receipt")
        if run_image or run_mock:
            st.session_state.pop("receipt_result", None)
            if run_image and image is None:
                st.info("Chọn ảnh hóa đơn trước khi phân tích.")
            else:
                try:
                    with st.spinner("Đang đọc hóa đơn…"):
                        extension = (
                            image.name.rsplit(".", 1)[-1].lower() if image else "jpg"
                        )
                        mime = {"png": "image/png", "webp": "image/webp"}.get(
                            extension, "image/jpeg"
                        )
                        st.session_state["receipt_result"] = asyncio.run(
                            extract_image(
                                image.getvalue()
                                if run_image and image is not None
                                else b"mock-receipt",
                                mime,
                                mock=run_mock,
                                api_key=st.session_state.get("qwen_api_key") or None,
                            )
                        )
                        st.session_state["receipt_result"]["input_id"] = (
                            "MOCK"
                            if run_mock
                            else hashlib.sha256(image.getvalue()).hexdigest()
                        )
                except HANDLED_ERRORS as exc:
                    friendly_error(
                        "Đọc hóa đơn" if run_mock else "Đọc hóa đơn (Qwen → Gemini)",
                        exc,
                    )
        if "receipt_result" in st.session_state and (
            st.session_state["receipt_result"].get("input_id") == "MOCK"
            or (
                image is not None
                and st.session_state["receipt_result"].get("input_id")
                == hashlib.sha256(image.getvalue()).hexdigest()
            )
        ):
            result = st.session_state["receipt_result"]
            receipt = result["receipt"]
            columns = st.columns(3)
            columns[0].metric("Tổng hóa đơn", money(result["amount"]))
            columns[1].metric(
                "Kiểm tra số học",
                "Khớp" if receipt["is_arithmetic_valid"] else "Cần kiểm tra",
            )
            columns[2].metric("Latency", f"{result['latency']:.0f} ms")
            with st.expander("Thời gian đọc hóa đơn"):
                st.json(result.get("timings_ms", {}))
            st.write("**Cửa hàng:**", receipt["merchant_name"])
            st.write("**Danh mục:**", receipt["category"])
            st.write(
                "**Ngày giao dịch:**", receipt["transaction_date"] or "Chưa đọc được"
            )
            st.badge(
                "Powered by Gemini (Image fallback)"
                if result["source"] == "GEMINI_IMAGE"
                else "Powered by Qwen2.5-VL (Document VLM)",
                color="blue",
            )
            st.caption("Nguồn danh mục: " + result["category_source"])
            for warning in result.get("warnings", []):
                st.warning(warning)
            st.dataframe(receipt["items"], hide_index=True, width="stretch")
            if receipt["is_arithmetic_valid"]:
                st.success("Tổng các món khớp hóa đơn trong ngưỡng sai lệch 5%.")
            else:
                st.warning(
                    "Tổng tiền lệch hoặc thiếu chi tiết món. Cần người dùng xác nhận."
                )
            if result["mock"]:
                st.warning(
                    "MOCK VLM · hóa đơn mẫu, "
                    "không phải dữ liệu trích xuất từ ảnh tải lên."
                )
            else:
                st.caption("CLOUD · Qwen Structured Output")


def sidebar_controls() -> None:
    """Configure the providers used for receipt extraction and fallback."""
    with st.sidebar:
        with st.expander("Kết nối Qwen"):
            st.text_input(
                "Qwen API key (FPT Cloud / OpenRouter / DashScope)",
                type="password",
                key="qwen_api_key",
                help="Dùng cho đọc hóa đơn; để trống để dùng cấu hình cục bộ.",
            )
            st.caption("Key nhập tại đây chỉ dùng trong phiên làm việc hiện tại.")
        with st.expander("Kết nối Gemini"):
            st.text_input(
                "GEMINI_API_KEY",
                type="password",
                key="gemini_api_key",
                help=(
                    "Dùng khi cần xử lý dự phòng văn bản, âm thanh hoặc ảnh. "
                    "Để trống để dùng biến môi trường."
                ),
            )
            st.caption("Key nhập tại đây chỉ dùng trong phiên làm việc hiện tại.")


def main() -> None:
    """Compose the standalone Streamlit demo without importing the FastAPI app."""
    st.set_page_config(page_title="Kakeibo · AI Lab", page_icon="💸", layout="wide")
    st.title("Kakeibo · AI Lab")
    st.caption("Ghi chép và phân loại giao dịch từ văn bản, giọng nói hoặc hóa đơn")
    sidebar_controls()
    ingestion_screen()


if __name__ == "__main__":
    main()
