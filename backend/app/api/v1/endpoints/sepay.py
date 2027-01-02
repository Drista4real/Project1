"""SePay webhook endpoint for automatic bank transaction logging."""

import hmac
from typing import Annotated

import httpx
from fastapi import APIRouter, Header, HTTPException
from supabase import ClientOptions, create_client

from app.application.sepay import SepayWebhookService
from app.domain.sepay import SepayWebhookPayload
from app.infrastructure.ai.classifier.runtime import local_classifier
from app.infrastructure.config.settings import get_settings
from app.infrastructure.repositories.sepay import SupabaseSepayRepository

router = APIRouter(prefix="/api/v1/webhooks", tags=["Webhooks"])


def _verify_sepay_api_key(authorization: str | None) -> None:
    settings = get_settings()
    if settings.sepay_webhook_api_key is None:
        raise HTTPException(503, "SePay webhook is not configured")
    expected = settings.sepay_webhook_api_key.get_secret_value()
    if not authorization or not authorization.startswith("Apikey "):
        raise HTTPException(401, "Invalid SePay API key")
    provided = authorization.removeprefix("Apikey ").strip()
    if not hmac.compare_digest(provided, expected):
        raise HTTPException(401, "Invalid SePay API key")


@router.post("/sepay")
def receive_sepay_webhook(
    payload: SepayWebhookPayload,
    authorization: Annotated[str | None, Header()] = None,
):
    _verify_sepay_api_key(authorization)
    settings = get_settings()
    if not settings.supabase_url or not settings.supabase_service_role_key:
        raise HTTPException(503, "Supabase service role is not configured")

    with httpx.Client(timeout=10) as transport:
        client = create_client(
            str(settings.supabase_url),
            settings.supabase_service_role_key.get_secret_value(),
            options=ClientOptions(
                httpx_client=transport,
                persist_session=False,
                auto_refresh_token=False,
            ),
        )
        service = SepayWebhookService(
            SupabaseSepayRepository(client),
            classifier_provider=local_classifier,
        )
        result = service.process(payload)

    return {
        "success": True,
        "status": result.status,
        "transaction_id": result.transaction_id,
        "transaction_type": result.transaction_type,
        "needs_review": result.needs_review,
        "confidence_score": result.confidence_score,
        "category_predicted": result.category_predicted,
    }
