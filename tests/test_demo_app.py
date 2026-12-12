"""Streamlit integration tests for genuine local adapters and explicit mocks."""

from pathlib import Path

import pytest
from streamlit.testing.v1 import AppTest

ROOT = Path(__file__).resolve().parents[1]
APP = ROOT / "frontend/app.py"


@pytest.fixture
def demo(monkeypatch: pytest.MonkeyPatch) -> AppTest:
    """Prevent cloud traffic and initialize the actual Streamlit script."""
    monkeypatch.setenv("GEMINI_API_KEY", "")
    monkeypatch.setenv("OPENROUTER_API_KEY", "")
    app = AppTest.from_file(str(APP), default_timeout=60).run()
    assert not app.exception
    return app


def test_empty_inputs_and_mock_receipt(demo: AppTest) -> None:
    """Missing uploads are friendly; mock extraction displays valid receipt metrics."""
    demo.button(key="analyze_text").click().run()
    assert not demo.exception
    assert any("Nhập nội dung" in item.value for item in demo.info)
    demo.button(key="analyze_voice").click().run()
    assert not demo.exception
    assert any("Chọn file âm thanh" in item.value for item in demo.info)
    demo.button(key="analyze_receipt").click().run()
    assert not demo.exception
    assert any("Chọn ảnh" in item.value for item in demo.info)
    demo.button(key="quick_receipt").click().run()
    assert not demo.exception
    assert any("MOCK VLM" in item.value for item in demo.warning)
    assert any(
        "Powered by Qwen2.5-VL (Document VLM)" in item.value for item in demo.markdown
    )
    assert any(
        item.label == "Tổng hóa đơn" and item.value == "35.000 ₫"
        for item in demo.metric
    )


def test_cached_classification_missing_settings_dependency(
    demo: AppTest, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A missing settings dependency during rendering must not crash the page."""
    import builtins

    original_import = builtins.__import__

    def missing_settings(name: str, *args: object, **kwargs: object) -> object:
        if name == "app.infrastructure.config.settings":
            raise ModuleNotFoundError(
                "No module named 'pydantic_settings'", name="pydantic_settings"
            )
        return original_import(name, *args, **kwargs)

    demo.session_state["text_result"] = {"raw_input": ""}
    monkeypatch.setattr(builtins, "__import__", missing_settings)
    demo.run()
    assert not demo.exception
    assert any("requirements-demo.txt" in item.value for item in demo.error)


def test_local_text_and_voice(demo: AppTest) -> None:
    """Exercise actual cached PhoBERT/LoRA plus the missing-model ASR mock."""
    demo.text_input(key="transaction_text").set_value("cơm sườn 35k").run()
    demo.button(key="analyze_text").click().run()
    assert not demo.exception and not demo.error
    assert any(
        item.label == "Số tiền" and item.value == "35.000 ₫" for item in demo.metric
    )
    assert any(
        item.label == "Danh mục" and item.value == "Ăn uống" for item in demo.metric
    )
    demo.button(key="quick_voice").click().run()
    assert not demo.exception
    assert any("MOCK ASR" in item.value for item in demo.warning)


def test_prepare_local_models_and_stage_timings(demo: AppTest) -> None:
    """Preparation is visible and text analysis exposes separate timing stages."""
    demo.button(key="warmup_models").click().run()
    assert not demo.exception
    assert demo.session_state["model_preparation"]["status"] == "ready"
    demo.text_input(key="transaction_text").set_value("cơm sườn 35k").run()
    demo.button(key="analyze_text").click().run()
    assert not demo.exception
    timings = demo.session_state["text_result"]["timings_ms"]
    assert {"normalize_ms", "classifier_acquire_ms", "classify_ms"} <= timings.keys()
    assert all(value >= 0 for value in timings.values())


def test_standalone_lora_text_without_api(monkeypatch: pytest.MonkeyPatch) -> None:
    """The real LoRA adapter works through Streamlit with no API server."""
    import streamlit as st

    monkeypatch.syspath_prepend(str(ROOT / "backend"))
    from app.infrastructure.ai.classifier import runtime
    from app.infrastructure.config.settings import get_settings

    monkeypatch.delenv("CLASSIFIER_BACKEND", raising=False)
    monkeypatch.setenv("CLASSIFIER_DEVICE", "cpu")
    monkeypatch.setenv("HF_HUB_OFFLINE", "1")
    st.cache_resource.clear()
    get_settings.cache_clear()
    runtime._load_local_classifier.cache_clear()
    try:
        demo = AppTest.from_file(str(APP), default_timeout=60).run()
        demo.text_input(key="transaction_text").set_value("ăn trưa 40k").run()
        demo.button(key="analyze_text").click().run()
        assert not demo.exception and not demo.error
        assert any(
            item.label == "Danh mục" and item.value == "Ăn uống" for item in demo.metric
        )
        assert any(
            item.label == "Số tiền" and item.value == "40.000 ₫" for item in demo.metric
        )
        assert any("PhoBERT + LoRA" in item.value for item in demo.caption)
    finally:
        st.cache_resource.clear()
        get_settings.cache_clear()
        runtime._load_local_classifier.cache_clear()


def test_ingestion_tabs_and_provider_settings(demo: AppTest) -> None:
    """Expose the three input modes directly and keep provider keys private."""
    assert [tab.label for tab in demo.tabs] == ["Văn bản", "Giọng nói", "Hóa đơn"]
    assert not demo.sidebar.radio
    assert not demo.sidebar.date_input
    assert not demo.sidebar.number_input
    assert {widget.key for widget in demo.sidebar.text_input} == {
        "qwen_api_key",
        "gemini_api_key",
    }
    for widget in demo.sidebar.text_input:
        assert widget.proto.type == widget.proto.PASSWORD


def test_uploaded_voice_never_uses_mock(monkeypatch: pytest.MonkeyPatch) -> None:
    """Uploaded WAV cannot produce fabricated text when model weights are absent."""
    import io
    import wave
    from types import SimpleNamespace
    from unittest.mock import Mock

    import streamlit as st

    from app.infrastructure.ai.edge_asr import recognizer as asr_module

    buffer = io.BytesIO()
    with wave.open(buffer, "wb") as recording:
        recording.setnchannels(1)
        recording.setsampwidth(2)
        recording.setframerate(16000)
        recording.writeframes(b"\x00\x00" * 1600)
    uploaded = SimpleNamespace(
        name="voice.wav", type="audio/wav", getvalue=lambda: buffer.getvalue()
    )
    engine = Mock(is_mock=True)
    st.cache_resource.clear()
    monkeypatch.setenv("GEMINI_API_KEY", "")
    monkeypatch.setenv("OPENROUTER_API_KEY", "")
    monkeypatch.setattr(asr_module, "SherpaOnnxRecognizer", Mock(return_value=engine))

    def uploader(label: str, **kwargs: object) -> object:
        """Provide a WAV only to the voice widget; other uploads stay empty."""
        return uploaded if kwargs.get("key") == "voice_file" else None

    monkeypatch.setattr(st, "file_uploader", uploader)
    demo = AppTest.from_file(str(APP), default_timeout=60).run()
    demo.button(key="analyze_voice").click().run()
    assert not demo.exception
    assert any("Chưa cấu hình Gemini" in item.value for item in demo.error)
    assert "voice_result" not in demo.session_state
    engine.transcribe_and_normalize.assert_not_called()
    assert not demo.metric
    st.cache_resource.clear()


def test_uploaded_receipt_never_uses_mock(monkeypatch: pytest.MonkeyPatch) -> None:
    """Uploaded receipt images require real Qwen rather than a fabricated receipt."""
    import io
    from types import SimpleNamespace
    from unittest.mock import Mock

    import streamlit as st
    from google import genai
    from PIL import Image

    buffer = io.BytesIO()
    Image.new("RGB", (10, 10), color="white").save(buffer, format="PNG")
    uploaded = SimpleNamespace(name="receipt.png", getvalue=lambda: buffer.getvalue())
    monkeypatch.setenv("GEMINI_API_KEY", "")
    monkeypatch.setenv("OPENROUTER_API_KEY", "")
    constructor = Mock(
        side_effect=AssertionError("No API key: SDK must not be created")
    )
    monkeypatch.setattr(genai, "Client", constructor)

    def uploader(label: str, **kwargs: object) -> object:
        """Provide an uploaded receipt to the image widget only."""
        return uploaded if kwargs.get("key") == "receipt_file" else None

    monkeypatch.setattr(st, "file_uploader", uploader)
    demo = AppTest.from_file(str(APP), default_timeout=60).run()
    demo.button(key="analyze_receipt").click().run()
    assert not demo.exception
    assert any("Chưa cấu hình Gemini" in item.value for item in demo.error), [
        item.value for item in demo.error
    ]
    assert "receipt_result" not in demo.session_state
    assert not demo.metric
    constructor.assert_not_called()
    demo.button(key="quick_receipt").click().run()
    assert not demo.exception
    assert any("MOCK VLM" in item.value for item in demo.warning)
    constructor.assert_not_called()


def test_receipt_error_shows_field_diagnostics(
    demo: AppTest, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A rejected receipt shows safe field diagnostics without a saved result."""
    from unittest.mock import AsyncMock

    from app.infrastructure.ai.cloud_vlm._common import CloudVLMError
    from app.infrastructure.ai.cloud_vlm.qwen_client import QwenVLMReceiptExtractor

    monkeypatch.setattr(
        QwenVLMReceiptExtractor,
        "extract_receipt",
        AsyncMock(
            side_effect=CloudVLMError(
                "Invalid structured receipt",
                reason="validation",
                validation_details=("items.0.price: cần số nguyên",),
            )
        ),
    )
    demo.button(key="quick_receipt").click().run()
    assert not demo.exception
    assert any("items.0.price" in item.value for item in demo.caption)
    assert "receipt_result" not in demo.session_state
