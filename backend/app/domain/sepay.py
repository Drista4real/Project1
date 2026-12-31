"""Domain models and repository port for SePay bank webhooks."""

from dataclasses import dataclass
from decimal import Decimal
from typing import Literal, Protocol

from pydantic import BaseModel, ConfigDict, Field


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


@dataclass(frozen=True)
class CategoryCandidate:
    id: int
    name: str
    is_income: bool
    pillar: str | None = None


@dataclass(frozen=True)
class SepayWebhookResult:
    status: Literal["created", "duplicate", "ignored", "skipped_internal_in"]
    transaction_id: int | None = None
    transaction_type: Literal["income", "expense", "transfer"] | None = None
    needs_review: bool = False
    confidence_score: float | None = None
    category_predicted: str | None = None


class SepayRepository(Protocol):
    def find_linked_account(
        self, account_number: str, *, provider: str = "sepay"
    ) -> LinkedBankAccount | None: ...

    def list_user_linked_accounts(
        self, user_id: str, *, provider: str = "sepay"
    ) -> list[LinkedBankAccount]: ...

    def transaction_exists(self, external_ref: str) -> bool: ...

    def list_categories(self, user_id: str) -> list[CategoryCandidate]: ...

    def create_transaction(self, data: dict) -> int | None:
        """Insert a transaction row; return its id or None on duplicate external_ref."""
        ...
