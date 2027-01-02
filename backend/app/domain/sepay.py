"""Domain models and repository port for SePay bank webhooks."""

import re
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from typing import Literal, Protocol

from pydantic import BaseModel, ConfigDict, Field


def normalize_account_number(value: str) -> str:
    """Keep alphanumeric characters only and uppercase for reliable matching."""
    return re.sub(r"[^A-Za-z0-9]", "", value).upper()


def normalize_bank(value: str) -> str:
    """Compare bank names without case, spaces or punctuation."""
    return re.sub(r"[^A-Za-z0-9]", "", value).lower()


class SepayWebhookPayload(BaseModel):
    """Subset of SePay's webhook payload used for automated transaction logging."""

    model_config = ConfigDict(extra="ignore")

    id: int = Field(gt=0)
    gateway: str = Field(min_length=1, max_length=100)
    transactionDate: str = Field(min_length=1, max_length=64)
    accountNumber: str = Field(min_length=1, max_length=64)
    subAccount: str | None = Field(default=None, max_length=64)
    code: str | None = Field(default=None, max_length=128)
    content: str | None = Field(default=None, max_length=2000)
    transferType: Literal["in", "out"]
    description: str | None = Field(default=None, max_length=2000)
    transferAmount: Decimal = Field(gt=0, max_digits=15, decimal_places=2)
    referenceCode: str | None = Field(default=None, max_length=128)
    accumulated: Decimal | None = None


@dataclass(frozen=True)
class LinkedBankAccount:
    id: int
    user_id: str
    account_id: int
    bank_code: str
    account_number: str
    verification_code: str = ""
    verified: bool = False
    verification_ref: str | None = None


@dataclass(frozen=True)
class CategoryCandidate:
    id: int
    name: str
    is_income: bool


@dataclass(frozen=True)
class BankEntry:
    """A stored bank transaction that may be one side of an internal transfer."""

    id: int
    account_id: int
    transaction_date: datetime
    description: str = ""


@dataclass(frozen=True)
class SepayWebhookResult:
    status: Literal["created", "duplicate", "ignored", "verified"]
    transaction_id: int | None = None
    transaction_type: Literal["income", "expense", "transfer"] | None = None
    needs_review: bool = False
    confidence_score: float | None = None
    category_predicted: str | None = None


class SepayRepository(Protocol):
    def find_links(self, account_number: str) -> list[LinkedBankAccount]:
        """Active links to this number at any bank, verified or not.

        Links to archived wallets are left out.
        """
        ...

    def verify_link(
        self,
        link_id: int,
        *,
        external_ref: str,
        sepay_id: int,
        transaction_date: datetime,
        accumulated: Decimal | None,
    ) -> Literal["verified", "duplicate", "conflict", "ignored"]:
        """Verify a link and store its initial balance without an expense row."""
        ...

    def list_user_links(self, user_id: str) -> list[LinkedBankAccount]:
        """The user's active, verified links to wallets in use."""
        ...

    def find_delivery(self, user_id: str, external_ref: str) -> int | None:
        """The transaction that holds this delivery, merged or not."""
        ...

    def list_categories(self, user_id: str) -> list[CategoryCandidate]: ...

    def create_transaction(self, data: dict) -> int | None:
        """Insert a transaction row; return its id or None on duplicate external_ref."""
        ...

    def find_bank_entries(
        self,
        user_id: str,
        *,
        kind: Literal["income", "expense"],
        amount: Decimal,
        since: datetime,
        until: datetime,
    ) -> list[BankEntry]:
        """Bank transactions of this type and exact amount within the period."""
        ...

    def merge_transfer(self, user_id: str, *, out_id: int, in_id: int) -> bool:
        """Atomically turn the two sides into one transfer, kept under out_id.

        False when either side is no longer a separate expense or income.
        """
        ...
