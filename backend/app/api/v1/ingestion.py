"""Authenticated text, audio and receipt ingestion. Drafts never write a ledger."""

import io
import struct
import warnings
from dataclasses import replace
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Request
from PIL import Image, UnidentifiedImageError
from pydantic import BaseModel, Field
from starlette.concurrency import run_in_threadpool

from app.api.dependencies import UserDependency
from app.application.use_cases.ingest_receipt import IngestReceipt, InvalidReceiptTotal
from app.application.use_cases.parse_transaction import ParseTransaction
from app.domain.interfaces.transaction_parser_interface import TransactionDraft
from app.infrastructure.ai.cloud_vlm._common import CloudVLMError
from app.infrastructure.ai.cloud_vlm.media_fallback import (
    GeminiReceiptExtractor,
    Transcript,
    transcribe_pcm,
)
from app.infrastructure.ai.transaction_parser import NaturalTransactionParser

router = APIRouter(prefix="/api/v1/ingestion", tags=["AI ingestion"])
MAX_RECEIPT_BYTES = 8 * 1024 * 1024
MAX_RECEIPT_PIXELS = 20_000_000
RECEIPT_FORMATS = {"image/jpeg": "JPEG", "image/png": "PNG", "image/webp": "WEBP"}


class InputCategory(BaseModel):
    """Reference labels; saving still validates ownership separately."""

    name: str = Field(min_length=1, max_length=100)
    is_income: bool = False


class TextIngestionRequest(BaseModel):
    allow_cloud: bool = True
    text: str = Field(min_length=1, max_length=2000)
    categories: list[InputCategory] = Field(default_factory=list, max_length=50)


class TextIngestionResponse(BaseModel):
    """Unpersisted draft list, always reviewed before transaction creation."""

    drafts: tuple[TransactionDraft, ...]


def get_transaction_ingestor(request: TextIngestionRequest) -> ParseTransaction:
    """Configure text parsing without persisting the resulting draft."""
    return ParseTransaction(
        NaturalTransactionParser(
            allow_cloud=request.allow_cloud,
            expense_categories=tuple(
                c.name for c in request.categories if not c.is_income
            )
            or None,
            income_categories=tuple(c.name for c in request.categories if c.is_income)
            or None,
        )
    )


def get_receipt_ingestor(request: Request) -> IngestReceipt | None:
    """Reuse the application-owned adapter and HTTP pool, never a mock receipt."""
    extractor = getattr(request.app.state, "receipt_extractor", None)
    if extractor is None or extractor.is_mock:
        return None
    return IngestReceipt(extractor)


@router.post("/text")
async def ingest_text(
    request: TextIngestionRequest,
    user: UserDependency,
    use_case: Annotated[ParseTransaction, Depends(get_transaction_ingestor)],
) -> TextIngestionResponse:
    """Analyze authenticated input; saving still requires a transaction POST."""
    try:
        return TextIngestionResponse(drafts=await use_case.execute_many(request.text))
    except ValueError as exc:
        raise HTTPException(422, "Nội dung giao dịch không hợp lệ.") from exc


def validate_receipt_image(image: bytes, mime_type: str) -> None:
    """Verify the actual format and dimensions without retaining uploaded media."""
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("error", Image.DecompressionBombWarning)
            with Image.open(io.BytesIO(image)) as picture:
                if picture.format != RECEIPT_FORMATS[mime_type]:
                    raise ValueError("Ảnh không khớp định dạng đã chọn.")
                if picture.width * picture.height > MAX_RECEIPT_PIXELS:
                    raise ValueError("Ảnh quá lớn. Hãy chọn ảnh dưới 20 megapixel.")
                if getattr(picture, "n_frames", 1) != 1:
                    raise ValueError("Hãy chọn ảnh hóa đơn tĩnh.")
                picture.verify()
            with Image.open(io.BytesIO(image)) as picture:
                picture.load()
    except (
        OSError,
        SyntaxError,
        UnidentifiedImageError,
        Image.DecompressionBombError,
        Image.DecompressionBombWarning,
    ) as exc:
        raise ValueError("Ảnh không hợp lệ hoặc bị hỏng. Hãy chọn ảnh khác.") from exc


async def _bounded_upload(request: Request, limit: int, message: str) -> bytes:
    declared = request.headers.get("content-length")
    if declared is not None:
        try:
            size = int(declared)
        except ValueError as exc:
            raise HTTPException(400, "Kích thước không hợp lệ.") from exc
        if size < 0:
            raise HTTPException(400, "Kích thước không hợp lệ.")
        if size > limit:
            raise HTTPException(413, message)
    data = bytearray()
    async for chunk in request.stream():
        if len(data) + len(chunk) > limit:
            raise HTTPException(413, message)
        data.extend(chunk)
    return bytes(data)


@router.post("/audio")
async def recover_audio(request: Request, user: UserDependency) -> Transcript:
    """Only failed on-device ASR reaches this route. PCM16LE mono at 16 kHz."""
    if request.headers.get("content-type", "").strip().lower() != "audio/pcm":
        raise HTTPException(415, "Định dạng bản ghi không được hỗ trợ.")
    pcm = await _bounded_upload(request, 20 * 16000 * 2, "Bản ghi tối đa 20 giây.")
    message = "Chưa nghe rõ. Hãy ghi âm lại hoặc nhập thủ công."
    if (
        len(pcm) < 8000
        or len(pcm) % 2
        or not any(abs(s) > 163 for (s,) in struct.iter_unpack("<h", pcm))
    ):
        raise HTTPException(422, message)
    try:
        return await transcribe_pcm(pcm)
    except CloudVLMError as exc:
        raise HTTPException(503, message) from exc


async def _receipt_draft(
    primary: IngestReceipt | None, data: bytes, mime_type: str
) -> TransactionDraft:
    invalid_total = None
    if primary is not None:
        try:
            return await primary.draft(data, mime_type)
        except InvalidReceiptTotal as exc:
            invalid_total = exc
        except CloudVLMError:
            pass
    try:
        recovered = await IngestReceipt(GeminiReceiptExtractor()).draft(data, mime_type)
    except CloudVLMError:
        if invalid_total is not None:
            raise invalid_total from None
        raise
    return replace(recovered, source="GEMINI_IMAGE")


@router.post("/receipt", response_model=TextIngestionResponse)
async def upload_receipt(
    request: Request,
    user: UserDependency,
    use_case: Annotated[IngestReceipt | None, Depends(get_receipt_ingestor)],
) -> TextIngestionResponse:
    """Accept raw JPEG/PNG/WebP, capped while streaming, and return one draft."""
    mime_type = request.headers.get("content-type", "").split(";", 1)[0].strip().lower()
    if mime_type not in RECEIPT_FORMATS:
        raise HTTPException(415, "Hãy chọn ảnh JPEG, PNG hoặc WebP.")
    data = await _bounded_upload(
        request, MAX_RECEIPT_BYTES, "Ảnh tối đa 8 MB. Hãy chọn ảnh nhỏ hơn."
    )
    if not data:
        raise HTTPException(422, "Ảnh trống. Hãy chọn lại hóa đơn.")
    try:
        await run_in_threadpool(validate_receipt_image, data, mime_type)
        draft = await _receipt_draft(use_case, data, mime_type)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    except CloudVLMError as exc:
        messages = {
            "timeout": "Đọc hóa đơn quá lâu. Hãy thử lại hoặc nhập chữ.",
            "quota": "Dịch vụ đọc hóa đơn đã hết lượt. Hãy thử lại sau hoặc nhập chữ.",
            "validation": "Chưa đọc rõ hóa đơn. Hãy chọn ảnh rõ hơn hoặc nhập chữ.",
            "truncated": "Chưa đọc hết hóa đơn. Hãy chụp riêng phần cần nhập.",
        }
        raise HTTPException(
            503,
            messages.get(
                exc.reason,
                "Dịch vụ đọc hóa đơn tạm thời không khả dụng. Hãy thử lại sau.",
            ),
        ) from exc
    return TextIngestionResponse(drafts=(draft,))
