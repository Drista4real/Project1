"""Supabase repository adapter for SePay webhook ingestion."""

from datetime import UTC, datetime
from decimal import Decimal
from typing import Literal

from postgrest.exceptions import APIError
from supabase import Client

from app.domain.sepay import BankEntry, CategoryCandidate, LinkedBankAccount

LINK_COLUMNS = (
    "id, user_id, account_id, bank_code, account_number, verification_code, "
    "verified_at, accounts!inner(is_archived)"
)


def _link(row: dict) -> LinkedBankAccount:
    return LinkedBankAccount(
        id=int(row["id"]),
        user_id=str(row["user_id"]),
        account_id=int(row["account_id"]),
        bank_code=str(row["bank_code"]),
        account_number=str(row["account_number"]),
        verification_code=str(row["verification_code"]),
        verified=row["verified_at"] is not None,
    )


class SupabaseSepayRepository:
    """Runs with the server key, so every query names the user it is for."""

    def __init__(self, client: Client):
        self.client = client

    def _active_links(self):
        return (
            self.client.table("linked_bank_accounts")
            .select(LINK_COLUMNS)
            .eq("provider", "sepay")
            .eq("is_active", True)
            .eq("accounts.is_archived", False)
        )

    def find_links(self, account_number: str) -> list[LinkedBankAccount]:
        result = self._active_links().eq("account_number", account_number).execute()
        return [_link(row) for row in result.data]

    def mark_verified(self, link_id: int) -> bool:
        try:
            result = (
                self.client.table("linked_bank_accounts")
                .update({"verified_at": datetime.now(UTC).isoformat()})
                .eq("id", link_id)
                .execute()
            )
        except APIError as error:
            if error.code == "23505":
                return False
            raise
        return bool(result.data)

    def list_user_links(self, user_id: str) -> list[LinkedBankAccount]:
        result = self._active_links().eq("user_id", user_id).execute()
        return [link for link in map(_link, result.data) if link.verified]

    def find_delivery(self, user_id: str, external_ref: str) -> int | None:
        for column in ("external_ref", "counterpart_ref"):
            result = (
                self.client.table("transactions")
                .select("id")
                .eq("user_id", user_id)
                .eq(column, external_ref)
                .limit(1)
                .execute()
            )
            if result.data:
                return int(result.data[0]["id"])
        return None

    def list_categories(self, user_id: str) -> list[CategoryCandidate]:
        result = (
            self.client.table("categories")
            .select("id, name, is_income")
            .or_(f"user_id.is.null,user_id.eq.{user_id}")
            .execute()
        )
        return [
            CategoryCandidate(
                id=int(row["id"]),
                name=str(row["name"]),
                is_income=bool(row["is_income"]),
            )
            for row in result.data
        ]

    def create_transaction(self, data: dict) -> int | None:
        try:
            result = self.client.table("transactions").insert(data).execute()
        except APIError as error:
            if error.code == "23505":
                return None
            raise
        if not result.data:
            return None
        return int(result.data[0]["id"])

    def find_bank_entries(
        self,
        user_id: str,
        *,
        kind: Literal["income", "expense"],
        amount: Decimal,
        since: datetime,
        until: datetime,
    ) -> list[BankEntry]:
        result = (
            self.client.table("transactions")
            .select("id, account_id, transaction_date, raw_description")
            .eq("user_id", user_id)
            .eq("transaction_type", kind)
            .eq("amount", str(amount))
            .like("external_ref", "sepay:*")
            .gte("transaction_date", since.isoformat())
            .lte("transaction_date", until.isoformat())
            .execute()
        )
        return [
            BankEntry(
                id=int(row["id"]),
                account_id=int(row["account_id"]),
                transaction_date=datetime.fromisoformat(row["transaction_date"]),
                description=row["raw_description"] or "",
            )
            for row in result.data
            if row["account_id"] is not None
        ]

    def merge_transfer(self, user_id: str, *, out_id: int, in_id: int) -> bool:
        result = self.client.rpc(
            "merge_sepay_transfer",
            {
                "p_user_id": user_id,
                "p_out_id": out_id,
                "p_in_id": in_id,
                "p_verified": True,
            },
        ).execute()
        return result.data is True
