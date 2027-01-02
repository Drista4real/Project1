"""Process SePay webhooks into expenses, income, or internal transfers."""

from __future__ import annotations

import logging
import re
from collections.abc import Callable
from datetime import UTC, datetime, timedelta, timezone
from decimal import Decimal
from typing import Literal

from app.domain.interfaces.classifier_interface import (
    ClassificationResult,
    ITransactionClassifier,
)
from app.domain.sepay import (
    BankEntry,
    CategoryCandidate,
    LinkedBankAccount,
    SepayRepository,
    SepayWebhookPayload,
    SepayWebhookResult,
    normalize_account_number,
    normalize_bank,
)
from app.infrastructure.ai.classifier.config import CONFIDENCE_THRESHOLD

logger = logging.getLogger(__name__)

VN_TZ = timezone(timedelta(hours=7))

# How far apart the two sides of an internal transfer may be. Without an account
# number in either description only the amount and time match, so the period is
# shorter and the user is asked to check the result.
NAMED_TRANSFER_WINDOW = timedelta(minutes=30)
UNNAMED_TRANSFER_WINDOW = timedelta(minutes=5)

# Maps PhoBERT LoRA labels to keywords in Kakeibo system/user category names.
_LABEL_CATEGORY_KEYWORDS: dict[str, tuple[str, ...]] = {
    "Ăn uống": ("ăn uống", "cà phê", "đi chợ", "thực phẩm"),
    "Đi lại": ("xăng xe", "giao thông", "đi lại", "di chuyển"),
    "Mua sắm": ("mua sắm", "quần áo", "phụ kiện"),
    "Hóa đơn/Nhà ở": ("hóa đơn", "tiền thuê nhà", "điện nước", "internet", "nhà ở"),
    "Y tế": ("khám chữa bệnh", "thuốc men", "y tế", "sức khỏe"),
    "Khác": ("chi phí phát sinh khác", "khác"),
}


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
        return parsed.replace(tzinfo=VN_TZ).astimezone(UTC)
    return parsed.astimezone(UTC)


def extract_clean_description(payload: SepayWebhookPayload) -> str:
    """Choose the best free-text description for display and PhoBERT input."""
    raw = (payload.content or payload.description or "").strip()
    if not raw:
        return ""
    return re.sub(r"\s+", " ", raw)


def mentions_account(text: str, account_number: str) -> bool:
    """Whether the text holds this account number as one unbroken number."""
    number = normalize_account_number(account_number)
    if len(number) < 6:
        return False
    return re.search(rf"(?<!\d){number}(?!\d)", text.upper()) is not None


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
    """Records bank transactions once, in the verified owner's wallet."""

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
        """Store the transaction, then merge it if it is an internal transfer."""
        raw_description = (payload.content or payload.description or "").strip()
        match_text = f"{payload.content or ''} {payload.description or ''}"
        source = self._verified_link(payload, match_text)
        if source is None:
            return SepayWebhookResult(status="ignored")
        external_ref = f"sepay:{payload.id}"
        if self.repository.transaction_exists(source.user_id, external_ref):
            return SepayWebhookResult(status="duplicate")

        try:
            transaction_date = parse_sepay_datetime(payload.transactionDate)
            date_known = True
        except ValueError:
            logger.warning("SePay %s has an unreadable date", payload.id)
            transaction_date = datetime.now(UTC).replace(microsecond=0)
            date_known = False

        clean_description = extract_clean_description(payload) or None
        kind: Literal["income", "expense"] = (
            "income" if payload.transferType == "in" else "expense"
        )
        prediction = (
            self._classify(payload.id, clean_description)
            if kind == "expense" and clean_description
            else None
        )
        label = prediction.label if prediction else None
        confidence = (
            round(max(0.0, min(1.0, float(prediction.confidence))), 3)
            if prediction
            else 0.0
        )
        category = (
            match_category(
                label,
                self.repository.list_categories(source.user_id),
                is_income=False,
            )
            if label
            else None
        )
        is_verified = (
            label is not None and confidence >= self.confidence_threshold and date_known
        )
        # No pillar: reports then follow the category, also after the user
        # corrects it.
        created_id = self.repository.create_transaction(
            {
                "user_id": source.user_id,
                "account_id": source.account_id,
                "to_account_id": None,
                "category_id": category.id if category else None,
                "amount": str(payload.transferAmount),
                "transaction_type": kind,
                "raw_description": raw_description or None,
                "clean_description": clean_description,
                "category_predicted": label,
                "confidence_score": confidence,
                "is_verified": is_verified,
                "transaction_date": transaction_date.isoformat(),
                "external_ref": external_ref,
            }
        )
        if created_id is None:
            return SepayWebhookResult(status="duplicate")

        # An arrival time says nothing about when the money moved.
        if date_known:
            entry = BankEntry(
                id=created_id,
                account_id=source.account_id,
                transaction_date=transaction_date,
                description=match_text,
            )
            merged = self._merge_transfer(
                source.user_id, entry, kind, payload.transferAmount
            )
            if merged is not None:
                return merged
        return SepayWebhookResult(
            status="created",
            transaction_id=created_id,
            transaction_type=kind,
            needs_review=not is_verified,
            confidence_score=confidence,
            category_predicted=label,
        )

    def _verified_link(
        self, payload: SepayWebhookPayload, text: str
    ) -> LinkedBankAccount | None:
        """The verified link for this bank account, verifying one if it can.

        Only money leaving the account proves control of it. Anyone can send a
        small amount with their own code to somebody else's account.
        """
        bank = normalize_bank(payload.gateway)
        links = [
            link
            for link in self.repository.find_links(
                normalize_account_number(payload.accountNumber)
            )
            if normalize_bank(link.bank_code) == bank
        ]
        for link in links:
            if link.verified:
                return link
        if payload.transferType != "out":
            return None
        compact = normalize_account_number(text)
        for link in links:
            if (
                link.verification_code
                and link.verification_code in compact
                and self.repository.mark_verified(link.id)
            ):
                return link
        return None

    def _classify(self, payload_id: int, text: str) -> ClassificationResult | None:
        """Classify the payment; a model failure must not lose the transaction."""
        try:
            classifier = self.classifier_provider()
            return classifier.classify(text) if classifier is not None else None
        except Exception:
            logger.exception("Classification failed for SePay %s", payload_id)
            return None

    def _merge_transfer(
        self,
        user_id: str,
        entry: BankEntry,
        kind: Literal["income", "expense"],
        amount: Decimal,
    ) -> SepayWebhookResult | None:
        """Merge with the other side, if it is stored. Otherwise keep the entry.

        Each webhook stores its row before looking, so the later one always
        finds the earlier one, in either order.
        """
        numbers: dict[int, list[str]] = {}
        for link in self.repository.list_user_links(user_id):
            numbers.setdefault(link.account_id, []).append(link.account_number)
        if len(numbers) < 2:
            return None
        candidates = [
            other
            for other in self.repository.find_bank_entries(
                user_id,
                kind="expense" if kind == "income" else "income",
                amount=amount,
                since=entry.transaction_date - NAMED_TRANSFER_WINDOW,
                until=entry.transaction_date + NAMED_TRANSFER_WINDOW,
            )
            if other.account_id != entry.account_id and other.account_id in numbers
        ]

        def gap(other: BankEntry) -> timedelta:
            return abs(other.transaction_date - entry.transaction_date)

        def named(other: BankEntry) -> bool:
            return any(
                mentions_account(entry.description, number)
                for number in numbers[other.account_id]
            ) or any(
                mentions_account(other.description, number)
                for number in numbers.get(entry.account_id, [])
            )

        matches = sorted(filter(named, candidates), key=gap)
        verified = bool(matches)
        if not matches:
            matches = [o for o in candidates if gap(o) <= UNNAMED_TRANSFER_WINDOW]
            if len(matches) != 1:
                return None
        other = matches[0]
        out_id, in_id = (
            (entry.id, other.id) if kind == "expense" else (other.id, entry.id)
        )
        if not self.repository.merge_transfer(
            user_id, out_id=out_id, in_id=in_id, verified=verified
        ):
            return None
        return SepayWebhookResult(
            status="created",
            transaction_id=out_id,
            transaction_type="transfer",
            needs_review=not verified,
            confidence_score=1.0 if verified else 0.0,
        )
