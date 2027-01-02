"""Process SePay webhooks into expenses, income, or internal transfers."""

from __future__ import annotations

import logging
import re
import unicodedata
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

# How far apart the two sides of an internal transfer may be.
TRANSFER_WINDOW = timedelta(minutes=30)

# Maps PhoBERT LoRA labels to keywords in Kakeibo system/user category names.
_LABEL_CATEGORY_KEYWORDS: dict[str, tuple[str, ...]] = {
    "Ăn uống": ("ăn uống", "cà phê", "đi chợ", "thực phẩm"),
    "Đi lại": ("xăng xe", "giao thông", "đi lại", "di chuyển"),
    "Mua sắm": ("mua sắm", "quần áo", "phụ kiện"),
    "Hóa đơn/Nhà ở": ("hóa đơn", "tiền thuê nhà", "điện nước", "internet", "nhà ở"),
    "Y tế": ("khám chữa bệnh", "thuốc men", "y tế", "sức khỏe"),
    "Khác": ("chi phí phát sinh khác", "khác"),
}

_ATM_WITHDRAWAL_PATTERNS = (
    re.compile(r"\bRUT\s*(?:TIEN\s*(?:MAT\s*)?)?(?:TAI\s*)?ATM\b"),
    re.compile(r"\bATM\s+WITHDRAW(?:AL)?\b"),
    re.compile(r"\bRUT\s+TIEN\s+MAT\b"),
    re.compile(r"\bCASH\s+WITHDRAW(?:AL)?\b"),
)

_CASH_DEPOSIT_PATTERNS = (
    re.compile(r"\bNOP\s+TIEN\s+MAT\b"),
    re.compile(r"\bGUI\s+TIEN\s+MAT\b"),
    re.compile(r"\bCASH\s+DEPOSIT\b"),
    re.compile(r"\bCDM\s+(?:DEPOSIT|NOP\s+TIEN)\b"),
)


def _strip_accents_upper(value: str) -> str:
    normalized = unicodedata.normalize("NFD", value)
    ascii_only = "".join(ch for ch in normalized if unicodedata.category(ch) != "Mn")
    ascii_only = ascii_only.replace("đ", "d").replace("Đ", "D")
    return re.sub(r"\s+", " ", ascii_only).strip().upper()


def detect_cash_movement(text: str, transfer_type: str) -> str | None:
    """Detect ATM withdrawal ('atm_withdrawal') or cash deposit ('cash_deposit')."""
    if not text:
        return None
    upper = _strip_accents_upper(text)
    if transfer_type == "out":
        for pattern in _ATM_WITHDRAWAL_PATTERNS:
            if pattern.search(upper):
                return "atm_withdrawal"
    elif transfer_type == "in":
        for pattern in _CASH_DEPOSIT_PATTERNS:
            if pattern.search(upper):
                return "cash_deposit"
    return None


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
        external_ref = f"sepay:{payload.id}"

        try:
            transaction_date = parse_sepay_datetime(payload.transactionDate)
            date_known = True
        except ValueError:
            logger.warning("SePay %s has an unreadable date", payload.id)
            transaction_date = datetime.now(UTC).replace(microsecond=0)
            date_known = False

        accumulated = (
            payload.accumulated
            if payload.accumulated is not None and payload.accumulated > 0
            else None
        )

        source, outcome = self._resolve_link(
            payload,
            match_text,
            external_ref=external_ref,
            transaction_date=transaction_date,
            accumulated=accumulated if date_known else None,
        )
        if outcome is not None:
            return SepayWebhookResult(status=outcome)
        assert source is not None

        kind: Literal["income", "expense"] = (
            "income" if payload.transferType == "in" else "expense"
        )

        def merge(transaction_id: int) -> SepayWebhookResult | None:
            # An arrival time says nothing about when the money moved.
            if not date_known:
                return None
            entry = BankEntry(
                id=transaction_id,
                account_id=source.account_id,
                transaction_date=transaction_date,
                description=match_text,
            )
            return self._merge_transfer(
                source.user_id, entry, kind, payload.transferAmount
            )

        stored_id = self.repository.find_delivery(source.user_id, external_ref)
        if stored_id is not None:
            # The first delivery may have failed between storing and merging.
            return merge(stored_id) or SepayWebhookResult(status="duplicate")

        clean_description = extract_clean_description(payload) or None

        # Check ATM withdrawal / cash deposit BEFORE PhoBERT (KZ-23 D1).
        cash_movement = detect_cash_movement(match_text, payload.transferType)
        if cash_movement is not None:
            find_cash = getattr(self.repository, "find_cash_account_id", None)
            is_bank_only = getattr(self.repository, "is_bank_only_mode", None)
            cash_id = (
                None
                if (callable(is_bank_only) and is_bank_only(source.user_id))
                or not callable(find_cash)
                else find_cash(source.user_id)
            )
            if cash_id is not None and cash_id != source.account_id:
                from_id = (
                    source.account_id if cash_movement == "atm_withdrawal" else cash_id
                )
                to_id = (
                    cash_id if cash_movement == "atm_withdrawal" else source.account_id
                )
                tx_id = self._persist_transaction(
                    source=source,
                    account_id=from_id,
                    to_account_id=to_id,
                    category_id=None,
                    amount=payload.transferAmount,
                    kind="transfer",
                    raw_description=raw_description or None,
                    clean_description=clean_description,
                    label=None,
                    confidence=1.0,
                    is_verified=True,
                    transaction_date=transaction_date,
                    external_ref=external_ref,
                    sepay_id=payload.id,
                    accumulated=accumulated,
                )
                if tx_id is None:
                    return SepayWebhookResult(status="duplicate")
                return SepayWebhookResult(
                    status="created",
                    transaction_id=tx_id,
                    transaction_type="transfer",
                    needs_review=False,
                    confidence_score=1.0,
                )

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
            category is not None
            and confidence >= self.confidence_threshold
            and date_known
        )
        # No pillar: reports then follow the category, also after the user
        # corrects it.
        created_id = self._persist_transaction(
            source=source,
            account_id=source.account_id,
            to_account_id=None,
            category_id=category.id if category else None,
            amount=payload.transferAmount,
            kind=kind,
            raw_description=raw_description or None,
            clean_description=clean_description,
            label=label,
            confidence=confidence,
            is_verified=is_verified,
            transaction_date=transaction_date,
            external_ref=external_ref,
            sepay_id=payload.id,
            accumulated=accumulated,
        )
        if created_id is None:
            return SepayWebhookResult(status="duplicate")

        return merge(created_id) or SepayWebhookResult(
            status="created",
            transaction_id=created_id,
            transaction_type=kind,
            needs_review=not is_verified,
            confidence_score=confidence,
            category_predicted=label,
        )

    def _resolve_link(
        self,
        payload: SepayWebhookPayload,
        text: str,
        *,
        external_ref: str,
        transaction_date: datetime,
        accumulated: Decimal | None,
    ) -> tuple[
        LinkedBankAccount | None, Literal["ignored", "verified", "duplicate"] | None
    ]:
        """Return a verified link for recording, or a terminal verification outcome.

        Only money leaving the account proves control of it. Anyone can send a
        small amount with their own code to somebody else's account. Per ADR 0021,
        the verification transfer sets the initial balance and is never logged as
        an expense.
        """

        def ignore(reason: str) -> None:
            logger.warning(
                "SePay %s from %r ignored: %s", payload.id, payload.gateway, reason
            )

        bank = normalize_bank(payload.gateway)
        same_number = self.repository.find_links(
            normalize_account_number(payload.accountNumber)
        )
        links = [link for link in same_number if normalize_bank(link.bank_code) == bank]
        if not links:
            ignore(
                "the account is linked under another bank name"
                if same_number
                else "no active link to this account"
            )
            return None, "ignored"
        for link in links:
            if link.verified:
                if link.verification_ref == external_ref:
                    return None, "duplicate"
                return link, None
        if payload.transferType != "out":
            ignore("the link is not verified")
            return None, "ignored"
        compact = normalize_account_number(text)
        for link in links:
            if link.verification_code and link.verification_code in compact:
                status = self.repository.verify_link(
                    link.id,
                    external_ref=external_ref,
                    sepay_id=payload.id,
                    transaction_date=transaction_date,
                    accumulated=accumulated,
                )
                if status in ("verified", "duplicate"):
                    return None, status
        ignore("the link is not verified and no valid code was sent")
        return None, "ignored"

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

        One side must name the other's account number. Equal amounts close in
        time can be a payment and an unrelated refund, and merging deletes the
        income.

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
                since=entry.transaction_date - TRANSFER_WINDOW,
                until=entry.transaction_date + TRANSFER_WINDOW,
            )
            if other.account_id != entry.account_id and other.account_id in numbers
        ]

        def named(other: BankEntry) -> bool:
            return any(
                mentions_account(entry.description, number)
                for number in numbers[other.account_id]
            ) or any(
                mentions_account(other.description, number)
                for number in numbers.get(entry.account_id, [])
            )

        other = min(
            filter(named, candidates),
            key=lambda o: abs(o.transaction_date - entry.transaction_date),
            default=None,
        )
        if other is None:
            return None
        out_id, in_id = (
            (entry.id, other.id) if kind == "expense" else (other.id, entry.id)
        )
        if not self.repository.merge_transfer(user_id, out_id=out_id, in_id=in_id):
            return None
        return SepayWebhookResult(
            status="created",
            transaction_id=out_id,
            transaction_type="transfer",
            confidence_score=1.0,
        )

    def _persist_transaction(
        self,
        *,
        source: LinkedBankAccount,
        account_id: int,
        to_account_id: int | None,
        category_id: int | None,
        amount: Decimal,
        kind: Literal["income", "expense", "transfer"],
        raw_description: str | None,
        clean_description: str | None,
        label: str | None,
        confidence: float,
        is_verified: bool,
        transaction_date: datetime,
        external_ref: str,
        sepay_id: int,
        accumulated: Decimal | None,
    ) -> int | None:
        recorder = getattr(self.repository, "record_sepay_transaction", None)
        if callable(recorder):
            tx_id, status = recorder(
                {
                    "link_id": source.id,
                    "bank_account_id": source.account_id,
                    "user_id": source.user_id,
                    "account_id": account_id,
                    "to_account_id": to_account_id,
                    "category_id": category_id,
                    "amount": str(amount),
                    "transaction_type": kind,
                    "raw_description": raw_description,
                    "clean_description": clean_description,
                    "category_predicted": label,
                    "confidence_score": confidence,
                    "is_verified": is_verified,
                    "transaction_date": transaction_date.isoformat(),
                    "external_ref": external_ref,
                    "sepay_id": sepay_id,
                    "accumulated": str(accumulated)
                    if accumulated is not None
                    else None,
                }
            )
            return None if status == "duplicate" else tx_id
        return self.repository.create_transaction(
            {
                "user_id": source.user_id,
                "account_id": account_id,
                "to_account_id": to_account_id,
                "category_id": category_id,
                "amount": str(amount),
                "transaction_type": kind,
                "raw_description": raw_description,
                "clean_description": clean_description,
                "category_predicted": label,
                "confidence_score": confidence,
                "is_verified": is_verified,
                "transaction_date": transaction_date.isoformat(),
                "external_ref": external_ref,
            }
        )
