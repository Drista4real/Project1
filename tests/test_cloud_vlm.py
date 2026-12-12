"""Model 4 schema, arithmetic, mock extraction and cloud configuration tests."""

import asyncio
from decimal import Decimal
from pathlib import Path
from unittest.mock import Mock

import httpx
import pytest
from app.application.use_cases.ingest_receipt import IngestReceipt
from app.domain.interfaces.vlm_interface import IReceiptExtractor
from app.infrastructure.ai.cloud_vlm.client import (
    QwenVLMReceiptExtractor,
    check_receipt_arithmetic,
)
from app.infrastructure.ai.cloud_vlm.schemas import (
    ReceiptExtractionResult,
    ReceiptItemSchema,
)
from pydantic import ValidationError


def receipt(**updates: object) -> ReceiptExtractionResult:
    """Create a valid extraction with optional overrides for each boundary test."""
    values = {
        "merchant_name": "Quán ăn",
        "transaction_date": "2026-10-12",
        "items": [ReceiptItemSchema(name="Cơm", quantity=2, price=35_000)],
        "total_amount": 70_000,
        "category": "Ăn uống",
        "confidence_score": 0.1,
        "is_arithmetic_valid": False,
    }
    values.update(updates)
    return ReceiptExtractionResult.model_validate(values)


@pytest.mark.parametrize(
    ("price", "total", "valid"),
    [
        (100, 100, True),
        (105, 100, True),
        (95, 100, True),
        (106, 100, False),
        (94, 100, False),
        (0, 0, True),
        (1, 0, False),
    ],
)
def test_arithmetic_tolerance(price: int, total: int, valid: bool) -> None:
    """Check exact-match and inclusive 5% bounds using integer arithmetic."""
    result = check_receipt_arithmetic(
        receipt(
            items=[ReceiptItemSchema(name="Món", price=price)],
            total_amount=total,
            is_arithmetic_valid=True,
            confidence_score=1.0,
        )
    )
    assert result.is_arithmetic_valid is valid
    assert result.confidence_score == (0.95 if valid else 0.60)


def test_quantity_and_missing_items() -> None:
    """Use quantity times unit price; unreadable line items always require review."""
    original = receipt()
    result = check_receipt_arithmetic(original)
    assert result.is_arithmetic_valid
    assert original.confidence_score == 0.1
    unreadable = check_receipt_arithmetic(receipt(items=[]))
    assert not unreadable.is_arithmetic_valid
    assert unreadable.confidence_score == 0.60
    assert not check_receipt_arithmetic(
        receipt(items=[], total_amount=0)
    ).is_arithmetic_valid


@pytest.mark.parametrize(
    "updates",
    [
        {"total_amount": -1},
        {"total_amount": "70000"},
        {"total_amount": True},
        {"confidence_score": 1.1},
        {"confidence_score": float("nan")},
        {"category": "food"},
        {"transaction_date": "2026-02-30"},
        {"transaction_date": "12/10/2026"},
        {"merchant_name": "  "},
        {"extra": 1},
    ],
)
def test_receipt_validation(updates: dict[str, object]) -> None:
    """Reject invalid date, money, category, confidence, and unexpected fields."""
    with pytest.raises(ValidationError):
        receipt(**updates)


@pytest.mark.parametrize(
    "updates", [{"quantity": 0}, {"quantity": True}, {"price": -1}, {"price": 1.5}]
)
def test_item_validation(updates: dict[str, object]) -> None:
    """Require integral nonnegative prices and positive integral quantities."""
    values = {"name": "Món", "price": 100}
    values.update(updates)
    with pytest.raises(ValidationError):
        ReceiptItemSchema.model_validate(values)


def test_receipt_json_schema() -> None:
    """Check the default item quantity and the full receipt JSON schema."""
    assert ReceiptItemSchema(name="Món", price=100).quantity == 1
    schema = ReceiptExtractionResult.model_json_schema()
    assert "items" in schema["properties"]
    assert schema["additionalProperties"] is False


def test_default_test_and_missing_key_mock(monkeypatch: pytest.MonkeyPatch) -> None:
    """CI defaults to no network even if a key is accidentally present."""
    monkeypatch.setenv("QWEN_BASE_URL", "https://openrouter.ai/api/v1")
    monkeypatch.setenv("OPENROUTER_API_KEY", "dummy-test-secret")
    constructor = Mock(side_effect=AssertionError("Network client must not be created"))
    monkeypatch.setattr(httpx, "AsyncClient", constructor)
    extractor = QwenVLMReceiptExtractor()
    assert extractor.is_mock
    assert IReceiptExtractor in type(extractor).__mro__
    result = asyncio.run(extractor.extract_receipt(b"fixture"))
    assert result.is_arithmetic_valid and result.confidence_score == 0.95
    assert QwenVLMReceiptExtractor(api_key="", test_mode=False).is_mock
    constructor.assert_not_called()


def test_mock_domain_use_case() -> None:
    """Keep receipt review fields across the domain boundary."""
    extractor = QwenVLMReceiptExtractor(api_key="")
    result = asyncio.run(IngestReceipt(extractor).execute(b"fixture"))
    assert result.total == Decimal(35000)
    assert result.is_arithmetic_valid and result.confidence_score == 0.95
    assert result.items[0].price == 35000


@pytest.mark.parametrize("mime", ["text/plain", "application/pdf"])
def test_image_validation(mime: str) -> None:
    """Validate even mock inputs to keep the real and mock contracts consistent."""
    extractor = QwenVLMReceiptExtractor(api_key="")
    with pytest.raises(ValueError):
        asyncio.run(extractor.extract_receipt(b"image", mime))
    with pytest.raises(ValueError):
        asyncio.run(extractor.extract_receipt(b""))


@pytest.mark.parametrize("timeout", [0, -1, float("inf"), float("nan")])
def test_timeout_configuration(timeout: float) -> None:
    """Reject invalid deadlines before allocating HTTP resources."""
    with pytest.raises(ValueError):
        QwenVLMReceiptExtractor(timeout_seconds=timeout)


def test_local_key_configuration(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Use ignored dotenv files with explicit environment precedence."""
    from app.infrastructure.ai.cloud_vlm import _common, _gemini

    monkeypatch.setattr(_common, "PROJECT_ROOT", tmp_path)
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    (tmp_path / "backend").mkdir()
    (tmp_path / "backend/.env").write_text(
        "GEMINI_API_KEY='local-test-key'\n", encoding="utf-8"
    )
    assert _gemini.configured_api_key() == "local-test-key"
    monkeypatch.setenv("GEMINI_API_KEY", "environment-test-key")
    assert _gemini.configured_api_key() == "environment-test-key"
    monkeypatch.setenv("GEMINI_API_KEY", "")
    assert _gemini.configured_api_key() == ""
