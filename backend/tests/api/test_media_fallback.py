"""Exercise the real ingestion routes with in-memory media and no cloud traffic."""

import io
import wave
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest
from fastapi.testclient import TestClient
from PIL import Image

from app.api.dependencies import UserContext, get_user_context
from app.domain.interfaces.vlm_interface import ReceiptData
from app.infrastructure.ai import transaction_parser
from app.infrastructure.ai.cloud_vlm import _gemini
from app.infrastructure.ai.cloud_vlm._common import CloudVLMError
from app.main import app

PCM = b"\x00\x10" * 16000
AUDIO = "/api/v1/ingestion/audio"
HEADERS = {"Content-Type": "audio/pcm"}


@pytest.fixture
def media(monkeypatch):
    generate = AsyncMock()
    client = SimpleNamespace(
        aio=SimpleNamespace(
            models=SimpleNamespace(generate_content=generate), aclose=AsyncMock()
        )
    )
    monkeypatch.setattr(_gemini, "create_client", lambda *args, **kwargs: client)
    monkeypatch.setenv("GEMINI_AUDIO_MODEL", "audio-test")
    monkeypatch.setenv("GEMINI_RECEIPT_MODEL", "image-test")
    monkeypatch.setattr(transaction_parser, "local_classifier", lambda: None)
    primary = AsyncMock(side_effect=CloudVLMError("private", reason="timeout"))
    monkeypatch.setattr(
        app.state,
        "receipt_extractor",
        SimpleNamespace(is_mock=False, extract=primary),
        raising=False,
    )
    app.dependency_overrides[get_user_context] = lambda: UserContext(
        client=SimpleNamespace(), user_id="test-user"
    )
    try:
        yield TestClient(app), generate, primary
    finally:
        app.dependency_overrides.pop(get_user_context, None)


def test_only_image_recovery_gets_30_seconds_at_both_timeout_layers(media):
    api, generate, _ = media
    generate.return_value = SimpleNamespace(parsed={"text": "ăn sáng 30k"})
    with (
        patch.object(_gemini, "create_client", wraps=_gemini.create_client) as client,
        patch.object(
            _gemini, "generate_structured", wraps=_gemini.generate_structured
        ) as request,
    ):
        assert api.post(AUDIO, content=PCM, headers=HEADERS).status_code == 200
        generate.return_value = SimpleNamespace(parsed={})
        result, _ = receipt(api)
        assert result.status_code == 503
        assert [call.args[2] for call in client.call_args_list] == [20, 30]
        assert [call.args[4] for call in request.await_args_list] == [20, 30]


def test_default_media_models_stay_separate_from_chat(media, monkeypatch):
    api, generate, _ = media
    for key in ("GEMINI_INPUT_MODEL", "GEMINI_AUDIO_MODEL", "GEMINI_RECEIPT_MODEL"):
        monkeypatch.setenv(key, "")
    monkeypatch.setenv("GEMINI_MODEL", "chat-only")
    monkeypatch.setenv("GEMINI_FALLBACK_MODEL", "chat-backup")
    generate.return_value = SimpleNamespace(parsed={"text": "ăn sáng 30k"})
    assert api.post(AUDIO, content=PCM, headers=HEADERS).status_code == 200
    assert generate.await_args.kwargs["model"] == "gemini-3.5-flash-lite"
    generate.return_value = SimpleNamespace(
        parsed={
            "merchant_name": "Quán",
            "total_amount": 30000,
            "items": [],
            "category": "Ăn uống",
            "confidence_score": 0.0,
            "currency": "VND",
        }
    )
    result, _ = receipt(api)
    assert result.status_code == 200
    assert generate.await_args.kwargs["model"] == "gemini-4-hydrogen"
    assert generate.await_args.kwargs["config"].temperature is None


def test_audio_preserves_pcm_then_reuses_text_without_second_cloud_call(media):
    api, generate, _ = media
    generate.return_value = SimpleNamespace(parsed={"text": "  xyz 50k "})
    result = api.post(AUDIO, content=PCM, headers=HEADERS)
    assert result.status_code == 200
    assert result.json() == {"text": "xyz 50k"}
    sent = generate.await_args.kwargs
    assert sent["model"] == "audio-test"
    audio = sent["contents"][1].inline_data
    assert audio.mime_type == "audio/wav"
    with wave.open(io.BytesIO(audio.data)) as wav:
        assert (wav.getnchannels(), wav.getframerate(), wav.getsampwidth()) == (
            1,
            16000,
            2,
        )
        assert wav.readframes(16000) == PCM


def test_recovered_text_uses_local_parser_only(media, monkeypatch):
    api, _, _ = media

    def unexpected(*args):
        pytest.fail("A recovered transcript already used its Gemini call")

    monkeypatch.setattr(transaction_parser, "create_client", unexpected)
    result = api.post(
        "/api/v1/ingestion/text",
        json={
            "text": "xyz 50k",
            "allow_cloud": False,
            "categories": [{"name": "Khác"}],
        },
    )
    (draft,) = result.json()["drafts"]
    assert draft["amount"] == 50000 and draft["warnings"]


@pytest.mark.parametrize(
    ("data", "status"),
    [
        (b"", 422),
        (PCM[:-1], 422),
        (PCM[:100], 422),
        (bytes(32000), 422),
        (PCM * 20 + b"12", 413),
    ],
    ids=["empty", "odd", "short", "silent", "oversize"],
)
def test_invalid_audio_stays_private(media, data, status):
    api, generate, _ = media
    result = api.post(AUDIO, content=data, headers=HEADERS)
    assert result.status_code == status
    generate.assert_not_awaited()


def test_audio_requires_authentication(media):
    api, generate, _ = media
    app.dependency_overrides.pop(get_user_context)
    assert api.post(AUDIO, content=PCM, headers=HEADERS).status_code == 401
    generate.assert_not_awaited()


def test_unintelligible_audio_returns_safe_manual_recovery(media):
    api, generate, _ = media
    generate.return_value = SimpleNamespace(parsed={"text": "  "})
    result = api.post(AUDIO, content=PCM, headers=HEADERS)
    assert result.status_code in (422, 503)
    assert "nhập" in result.json()["detail"]
    assert generate.await_count == 1


def receipt(api):
    image = io.BytesIO()
    Image.new("RGB", (10, 10)).save(image, format="PNG")
    data = image.getvalue()
    return api.post(
        "/api/v1/ingestion/receipt", content=data, headers={"Content-Type": "image/png"}
    ), data


@pytest.mark.parametrize("reason", ["timeout", "validation", "truncated", "zero"])
def test_failed_qwen_recovers_once_and_checks_printed_total(media, reason):
    api, generate, primary = media
    if reason == "zero":
        primary.side_effect = None
        primary.return_value = ReceiptData(merchant=None, total=Decimal(0))
    else:
        primary.side_effect = CloudVLMError("private", reason=reason)
    generate.return_value = SimpleNamespace(
        parsed={
            "merchant_name": "Quán",
            "transaction_date": "2026-11-10",
            "total_amount": 50000,
            "items": [],
            "category": "Ăn uống",
            "confidence_score": 1.0,
            "is_arithmetic_valid": True,
            "currency": "VND",
        }
    )
    result, data = receipt(api)
    assert result.status_code == 200
    (draft,) = result.json()["drafts"]
    assert draft["source"] == "GEMINI_IMAGE" and draft["amount"] == 50000
    assert draft["occurred_on"] == "2026-11-10"
    assert any("chưa khớp" in warning for warning in draft["warnings"])
    assert generate.await_count == 1
    sent = generate.await_args.kwargs
    assert sent["model"] == "image-test"
    assert sent["contents"][1].inline_data.data == data


def test_qwen_readable_total_never_reuploads_on_arithmetic_warning(media):
    api, generate, primary = media
    primary.side_effect = None
    primary.return_value = ReceiptData(merchant=None, total=Decimal(50000))
    result, _ = receipt(api)
    assert result.json()["drafts"][0]["source"] == "QWEN"
    generate.assert_not_awaited()


def test_invalid_second_read_stops_without_a_draft_or_provider_details(media):
    api, generate, _ = media
    generate.return_value = SimpleNamespace(parsed={"merchant_name": "private"})
    result, _ = receipt(api)
    assert result.status_code == 503
    assert "private" not in result.text and "drafts" not in result.json()
    assert generate.await_count == 1
