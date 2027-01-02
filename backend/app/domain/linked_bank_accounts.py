"""Rules and repository port for the user's own bank links."""

from typing import Annotated, Protocol

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.domain.sepay import normalize_account_number
from app.domain.transactions import TransactionError

WalletId = Annotated[int, Field(gt=0)]


class BankLinkError(TransactionError):
    """A bank link request the user can correct."""


class BankLinkData(BaseModel):
    model_config = ConfigDict(extra="forbid")

    account_id: WalletId
    bank_code: str = Field(min_length=2, max_length=64)
    account_number: str = Field(min_length=4, max_length=64)
    account_name: str | None = Field(default=None, max_length=120)

    @field_validator("bank_code")
    @classmethod
    def clean_bank_code(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("bank_code is required")
        return cleaned

    @field_validator("account_number")
    @classmethod
    def clean_account_number(cls, value: str) -> str:
        normalized = normalize_account_number(value)
        if len(normalized) < 4:
            raise ValueError("account_number must have at least 4 characters")
        return normalized


class BankLinkRepository(Protocol):
    """Every method acts only on links and wallets of the signed-in user."""

    def wallet_in_use(self, account_id: int) -> bool: ...

    def list(self) -> list[dict]: ...

    def create(self, data: dict) -> dict: ...

    def update(self, link_id: int, changes: dict) -> dict | None: ...

    def delete(self, link_id: int) -> bool: ...
