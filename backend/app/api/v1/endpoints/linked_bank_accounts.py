"""User-facing CRUD endpoints for linked bank accounts (SePay)."""

from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Annotated, Literal

from fastapi import APIRouter, HTTPException, Path, Response
from pydantic import (
    AwareDatetime,
    BaseModel,
    ConfigDict,
    Field,
    field_validator,
    model_validator,
)

from app.api.dependencies import BankLinkDependency, UserDependency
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
    last_accumulated: Decimal | None = None
    last_accumulated_at: datetime | None = None
    discrepancy_amount: Decimal = Decimal("0")
    discrepancy_detected_at: datetime | None = None
    created_at: datetime | None = None
    updated_at: datetime | None = None


class ReconcileEntry(BaseModel):
    model_config = ConfigDict(extra="forbid")

    amount: Annotated[Decimal, Field(gt=0, max_digits=15, decimal_places=2)]
    transaction_type: Literal["income", "expense"]
    description: str = Field(min_length=1, max_length=500)
    category_id: Annotated[int, Field(gt=0)] | None = None
    transaction_date: AwareDatetime = Field(default_factory=lambda: datetime.now(UTC))


class ReconcileRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    entries: list[ReconcileEntry] = Field(min_length=1, max_length=20)
    request_id: str = Field(min_length=1, max_length=128)

    @field_validator("request_id")
    @classmethod
    def require_non_blank_request_id(cls, value: str) -> str:
        trimmed = value.strip()
        if not trimmed:
            raise ValueError("request_id must not be blank")
        return trimmed


_DISCREPANCY_GRACE_PERIOD = timedelta(hours=1)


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


@router.get("/discrepancies", response_model=list[LinkedBankAccountResponse])
def list_discrepancies(context: UserDependency):
    """Return active verified links with unresolved discrepancies older than 1 hour."""
    cutoff = datetime.now(UTC) - _DISCREPANCY_GRACE_PERIOD
    result = (
        context.client.table("linked_bank_accounts")
        .select("*")
        .eq("user_id", context.user_id)
        .eq("is_active", True)
        .execute()
    )
    items = []
    for row in result.data:
        if row.get("verified_at") is None:
            continue
        diff = Decimal(str(row.get("discrepancy_amount") or "0"))
        detected = row.get("discrepancy_detected_at")
        if diff == 0 or detected is None:
            continue
        try:
            detected_dt = datetime.fromisoformat(str(detected).replace("Z", "+00:00"))
            if detected_dt.tzinfo is None:
                detected_dt = detected_dt.replace(tzinfo=UTC)
            if detected_dt <= cutoff:
                items.append(row)
        except ValueError:
            continue
    return items


@router.post("/{link_id}/reconcile", response_model=LinkedBankAccountResponse)
def reconcile_discrepancy(
    link_id: LinkId,
    payload: ReconcileRequest,
    context: UserDependency,
):
    """Explain a balance discrepancy atomically without altering the bank balance."""
    entries_payload = [
        {
            "amount": str(entry.amount),
            "transaction_type": entry.transaction_type,
            "description": entry.description.strip(),
            "category_id": entry.category_id,
            "transaction_date": entry.transaction_date.isoformat(),
        }
        for entry in payload.entries
    ]
    result = context.client.rpc(
        "reconcile_bank_discrepancy",
        {
            "p_link_id": link_id,
            "p_entries": entries_payload,
            "p_request_id": payload.request_id,
        },
    ).execute()
    if not result.data:
        raise HTTPException(404, "Linked bank account not found")
    return result.data[0] if isinstance(result.data, list) else result.data


@router.delete("/{link_id}", status_code=204)
def delete_linked_bank_account(link_id: LinkId, service: BankLinkDependency):
    service.delete(link_id)
    return Response(status_code=204)
