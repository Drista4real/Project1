"""User-facing CRUD endpoints for linked bank accounts (SePay)."""

from datetime import datetime
from typing import Annotated

from fastapi import APIRouter, Path, Response
from pydantic import BaseModel, ConfigDict, Field, model_validator

from app.api.dependencies import BankLinkDependency
from app.domain.linked_bank_accounts import BankLinkData, WalletId

router = APIRouter(prefix="/api/v1/linked-bank-accounts", tags=["Linked Bank Accounts"])

LinkId = Annotated[int, Path(gt=0)]


class LinkedBankAccountUpdate(BaseModel):
    """The bank and number stay fixed: verification covers exactly that pair."""

    model_config = ConfigDict(extra="forbid")

    account_id: WalletId | None = None
    account_name: str | None = Field(default=None, max_length=120)
    is_active: bool | None = None

    @model_validator(mode="after")
    def validate_patch(self) -> "LinkedBankAccountUpdate":
        if not self.model_fields_set:
            raise ValueError("Provide at least one field")
        for name in ("account_id", "is_active"):
            if name in self.model_fields_set and getattr(self, name) is None:
                raise ValueError(f"{name} cannot be null")
        return self


class LinkedBankAccountResponse(BaseModel):
    model_config = ConfigDict(extra="ignore")

    id: int
    user_id: str
    account_id: int
    bank_code: str
    account_number: str
    account_name: str | None = None
    provider: str = "sepay"
    is_active: bool = True
    verification_code: str
    verified_at: datetime | None = None
    created_at: datetime | None = None
    updated_at: datetime | None = None


@router.get("", response_model=list[LinkedBankAccountResponse])
def list_linked_bank_accounts(service: BankLinkDependency):
    return service.list()


@router.post("", response_model=LinkedBankAccountResponse, status_code=201)
def create_linked_bank_account(payload: BankLinkData, service: BankLinkDependency):
    return service.create(payload)


@router.patch("/{link_id}", response_model=LinkedBankAccountResponse)
def update_linked_bank_account(
    link_id: LinkId, payload: LinkedBankAccountUpdate, service: BankLinkDependency
):
    return service.update(link_id, payload.model_dump(exclude_unset=True))


@router.delete("/{link_id}", status_code=204)
def delete_linked_bank_account(link_id: LinkId, service: BankLinkDependency):
    service.delete(link_id)
    return Response(status_code=204)
