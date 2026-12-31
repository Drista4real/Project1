"""Process SePay webhooks into expenses, income, or internal transfers."""

from __future__ import annotations

import re
from collections.abc import Callable
from datetime import datetime, timedelta, timezone

from app.domain.interfaces.classifier_interface import ITransactionClassifier
from app.domain.sepay import (
    CategoryCandidate,
    LinkedBankAccount,
    SepayRepository,
    SepayWebhookPayload,
    SepayWebhookResult,
)
from app.infrastructure.ai.classifier.config import CONFIDENCE_THRESHOLD

VN_TZ = timezone(timedelta(hours=7))

# Maps PhoBERT LoRA labels to keywords in Kakeibo system/user category names.
_LABEL_CATEGORY_KEYWORDS: dict[str, tuple[str, ...]] = {
    "Ăn uống": ("ăn uống", "cà phê", "đi chợ", "thực phẩm"),
    "Đi lại": ("xăng xe", "giao thông", "đi lại", "di chuyển"),
    "Mua sắm": ("mua sắm", "quần áo", "phụ kiện"),
    "Hóa đơn/Nhà ở": ("hóa đơn", "tiền thuê nhà", "điện nước", "internet", "nhà ở"),
    "Y tế": ("khám chữa bệnh", "thuốc men", "y tế", "sức khỏe"),
    "Khác": ("chi phí phát sinh khác", "khác"),
}

_FALLBACK_PILLAR_BY_LABEL: dict[str, str] = {
    "Ăn uống": "needs",
    "Đi lại": "needs",
    "Mua sắm": "wants",
    "Hóa đơn/Nhà ở": "needs",
    "Y tế": "needs",
    "Khác": "unexpected",
}


def normalize_account_number(value: str) -> str:
    """Keep alphanumeric characters only and uppercase for reliable matching."""
    return re.sub(r"[^A-Za-z0-9]", "", value).upper()


def parse_sepay_datetime(raw: str) -> datetime:
    """Parse SePay timestamps (typically Asia/Ho_Chi_Minh local time)."""
    text = raw.strip()
    if text.endswith("Z"):
        text = f"{text[:-1]}+00:00"
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError:
        parsed = datetime.strptime(text, "%Y-%m-%d %H:%M:%S")
    if parsed.tzinfo is None:
        return parsed.replace(tzinfo=VN_TZ).astimezone(timezone.utc)
    return parsed.astimezone(timezone.utc)


def extract_clean_description(payload: SepayWebhookPayload) -> str:
    """Choose the best free-text description for display and PhoBERT input."""
    raw = (payload.content or payload.description or "").strip()
    if not raw:
        return ""
    return re.sub(r"\s+", " ", raw)


def find_matching_counterparty_account(
    source: LinkedBankAccount,
    user_accounts: list[LinkedBankAccount],
    text: str,
) -> LinkedBankAccount | None:
    """Return another linked wallet of the same user whose account number appears in text."""
    normalized_text = normalize_account_number(text)
    if not normalized_text:
        return None
    for candidate in user_accounts:
        if candidate.account_id == source.account_id:
            continue
        number = normalize_account_number(candidate.account_number)
        if len(number) < 6:
            continue
        if number in normalized_text:
            return candidate
    return None


def match_category(
    label: str | None,
    categories: list[CategoryCandidate],
    *,
    is_income: bool,
) -> CategoryCandidate | None:
    """Match a predicted label against the user's available categories."""
    if not label:
        return None
    eligible = [c for c in categories if c.is_income == is_income]
    lowered_label = label.casefold().strip()
    for category in eligible:
        if category.name.casefold().strip() == lowered_label:
            return category
    keywords = _LABEL_CATEGORY_KEYWORDS.get(label, (lowered_label,))
    for keyword in keywords:
        for category in eligible:
            if keyword in category.name.casefold():
                return category
    return None


class SepayWebhookService:
    """Handles SePay bank webhooks with idempotency, transfer detection, and PhoBERT."""

    def __init__(
        self,
        repository: SepayRepository,
        classifier_provider: Callable[[], ITransactionClassifier | None],
        *,
        confidence_threshold: float = CONFIDENCE_THRESHOLD,
    ) -> None:
        self.repository = repository
        self.classifier_provider = classifier_provider
        self.confidence_threshold = confidence_threshold

    def process(self, payload: SepayWebhookPayload) -> SepayWebhookResult:
        external_ref = f"sepay:{payload.id}"
        if self.repository.transaction_exists(external_ref):
            return SepayWebhookResult(status="duplicate")

        account_number = normalize_account_number(payload.accountNumber)
        source = self.repository.find_linked_account(account_number)
        if source is None:
            return SepayWebhookResult(status="ignored")

        raw_description = (payload.content or payload.description or "").strip() or None
        clean_description = extract_clean_description(payload) or None
        transaction_date = parse_sepay_datetime(payload.transactionDate)

        user_accounts = self.repository.list_user_linked_accounts(source.user_id)
        match_text = " ".join(
            part for part in (payload.content or "", payload.description or "") if part
        )
        counterparty = find_matching_counterparty_account(
            source, user_accounts, match_text
        )

        # Internal transfer between two linked accounts of the same user.
        if counterparty is not None:
            if payload.transferType == "in":
                # The outgoing webhook owns the single `transfer` record.
                return SepayWebhookResult(
                    status="skipped_internal_in",
                    transaction_type="transfer",
                )
            tx_data = {
                "user_id": source.user_id,
                "account_id": source.account_id,
                "to_account_id": counterparty.account_id,
                "category_id": None,
                "amount": str(payload.transferAmount),
                "transaction_type": "transfer",
                "raw_description": raw_description,
                "clean_description": clean_description,
                "category_predicted": None,
                "confidence_score": 1.0,
                "is_verified": True,
                "pillar": None,
                "transaction_date": transaction_date.isoformat(),
                "external_ref": external_ref,
            }
            created_id = self.repository.create_transaction(tx_data)
            if created_id is None:
                return SepayWebhookResult(status="duplicate")
            return SepayWebhookResult(
                status="created",
                transaction_id=created_id,
                transaction_type="transfer",
                needs_review=False,
                confidence_score=1.0,
            )

        if payload.transferType == "in":
            tx_data = {
                "user_id": source.user_id,
                "account_id": source.account_id,
                "to_account_id": None,
                "category_id": None,
                "amount": str(payload.transferAmount),
                "transaction_type": "income",
                "raw_description": raw_description,
                "clean_description": clean_description,
                "category_predicted": None,
                "confidence_score": 0.0,
                "is_verified": False,
                "pillar": "income",
                "transaction_date": transaction_date.isoformat(),
                "external_ref": external_ref,
            }
            created_id = self.repository.create_transaction(tx_data)
            if created_id is None:
                return SepayWebhookResult(status="duplicate")
            return SepayWebhookResult(
                status="created",
                transaction_id=created_id,
                transaction_type="income",
                needs_review=True,
                confidence_score=0.0,
            )

        # Outgoing payment: classify with PhoBERT.
        predicted_label: str | None = None
        confidence = 0.0
        classifier = self.classifier_provider()
        if classifier is not None and clean_description:
            prediction = classifier.classify(clean_description)
            predicted_label = prediction.label
            confidence = round(max(0.0, min(1.0, float(prediction.confidence))), 3)

        is_verified = (
            predicted_label is not None and confidence >= self.confidence_threshold
        )
        categories = self.repository.list_categories(source.user_id)
        matched_category = match_category(
            predicted_label, categories, is_income=False
        )
        pillar = (
            matched_category.pillar
            if matched_category and matched_category.pillar
            else _FALLBACK_PILLAR_BY_LABEL.get(predicted_label or "")
        )

        tx_data = {
            "user_id": source.user_id,
            "account_id": source.account_id,
            "to_account_id": None,
            "category_id": matched_category.id if matched_category else None,
            "amount": str(payload.transferAmount),
            "transaction_type": "expense",
            "raw_description": raw_description,
            "clean_description": clean_description,
            "category_predicted": predicted_label,
            "confidence_score": confidence,
            "is_verified": is_verified,
            "pillar": pillar,
            "transaction_date": transaction_date.isoformat(),
            "external_ref": external_ref,
        }
        created_id = self.repository.create_transaction(tx_data)
        if created_id is None:
            return SepayWebhookResult(status="duplicate")
        return SepayWebhookResult(
            status="created",
            transaction_id=created_id,
            transaction_type="expense",
            needs_review=not is_verified,
            confidence_score=confidence,
            category_predicted=predicted_label,
        )
