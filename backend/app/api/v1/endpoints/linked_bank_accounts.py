"""User-facing CRUD endpoints for linked bank accounts (SePay)."""

from datetime import datetime
from typing import Annotated

from fastapi import APIRouter, HTTPException, Response
from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.api.dependencies import UserDependency
from app.application.sepay import normalize_account_number

router = APIRouter(
    prefix="/api/v1/linked-bank-accounts", tags=["Linked Bank Accounts"]
)


class LinkedBankAccountCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    account_id: Annotated[int, Field(gt=0)]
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


class LinkedBankAccountUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    account_id: Annotated[int, Field(gt=0)] | None = None
    bank_code: str | None = Field(default=None, min_length=2, max_length=64)
    account_name: str | None = Field(default=None, max_length=120)
    is_active: bool | None = None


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
    created_at: datetime | None = None
    updated_at: datetime | None = None


def _ensure_user_account(context: UserDependency, account_id: int) -> None:
    result = (
        context.client.table("accounts")
        .select("id, is_archived")
        .eq("user_id", context.user_id)
        .eq("id", account_id)
        .limit(1)
        .execute()
    )
    if not result.data or result.data[0].get("is_archived"):
        raise HTTPException(422, "Account is unavailable")


@router.get("", response_model=list[LinkedBankAccountResponse])
def list_linked_bank_accounts(context: UserDependency):
    result = (
        context.client.table("linked_bank_accounts")
        .select("*")
        .eq("user_id", context.user_id)
        .order("created_at", desc=True)
        .execute()
    )
    return result.data


@router.post("", response_model=LinkedBankAccountResponse, status_code=201)
def create_linked_bank_account(
    payload: LinkedBankAccountCreate, context: UserDependency
):
    _ensure_user_account(context, payload.account_id)
    result = (
        context.client.table("linked_bank_accounts")
        .insert(
            {
                "user_id": context.user_id,
                "account_id": payload.account_id,
                "bank_code": payload.bank_code,
                "account_number": payload.account_number,
                "account_name": payload.account_name.strip()
                if payload.account_name
                else None,
                "provider": "sepay",
                "is_active": True,
            }
        )
        .execute()
    )
    return result.data[0]


@router.patch("/{link_id}", response_model=LinkedBankAccountResponse)
def update_linked_bank_account(
    link_id: Annotated[int, Field(gt=0)],
    payload: LinkedBankAccountUpdate,
    context: UserDependency,
):
    changes = payload.model_dump(exclude_unset=True)
    if not changes:
        raise HTTPException(422, "Provide at least one field")
    if "account_id" in changes:
        if changes["account_id"] is None:
            raise HTTPException(422, "account_id cannot be null")
        _ensure_user_account(context, changes["account_id"])
    if "bank_code" in changes and changes["bank_code"] is not None:
        changes["bank_code"] = changes["bank_code"].strip()
    if "account_name" in changes and changes["account_name"] is not None:
        changes["account_name"] = changes["account_name"].strip() or None
    result = (
        context.client.table("linked_bank_accounts")
        .update(changes)
        .eq("user_id", context.user_id)
        .eq("id", link_id)
        .execute()
    )
    if not result.data:
        raise HTTPException(404, "Linked bank account not found")
    return result.data[0]


@router.delete("/{link_id}", status_code=204)
def delete_linked_bank_account(
    link_id: Annotated[int, Field(gt=0)], context: UserDependency
):
    result = (
        context.client.table("linked_bank_accounts")
        .delete()
        .eq("user_id", context.user_id)
        .eq("id", link_id)
        .execute()
    )
    if not result.data:
        raise HTTPException(404, "Linked bank account not found")
    return Response(status_code=204)
