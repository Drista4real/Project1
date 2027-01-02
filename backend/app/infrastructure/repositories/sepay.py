"""Supabase repository adapter for SePay webhook ingestion."""

from datetime import datetime
from decimal import Decimal
from typing import Literal

from postgrest.exceptions import APIError
from supabase import Client

from app.domain.sepay import BankEntry, CategoryCandidate, LinkedBankAccount

LINK_COLUMNS = (
    "id, user_id, account_id, bank_code, account_number, verification_code, "
    "verified_at, verification_ref, accounts!inner(is_archived)"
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
        verification_ref=row.get("verification_ref"),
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

    def verify_link(
        self,
        link_id: int,
        *,
        external_ref: str,
        sepay_id: int,
        transaction_date: datetime,
        accumulated: Decimal | None,
    ) -> Literal["verified", "duplicate", "conflict", "ignored"]:
        result = self.client.rpc(
            "verify_sepay_link",
            {
                "p_link_id": link_id,
                "p_external_ref": external_ref,
                "p_sepay_id": sepay_id,
                "p_transaction_date": transaction_date.isoformat(),
                "p_accumulated": str(accumulated) if accumulated is not None else None,
            },
        ).execute()
        status = result.data if isinstance(result.data, str) else "ignored"
        if status in ("verified", "duplicate", "conflict", "ignored"):
            return status
        return "ignored"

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

    def find_cash_account_id(self, user_id: str) -> int | None:
        result = (
            self.client.table("accounts")
            .select("id")
            .eq("user_id", user_id)
            .eq("account_type", "cash")
            .eq("is_archived", False)
            .order("id")
            .limit(1)
            .execute()
        )
        return int(result.data[0]["id"]) if result.data else None

    def is_bank_only_mode(self, user_id: str) -> bool:
        result = (
            self.client.table("profiles")
            .select("bank_only_mode")
            .eq("id", user_id)
            .limit(1)
            .execute()
        )
        if not result.data:
            return False
        return bool(result.data[0].get("bank_only_mode", False))

    def record_sepay_transaction(self, data: dict) -> tuple[int | None, str]:
        result = self.client.rpc(
            "record_sepay_transaction",
            {
                "p_link_id": data["link_id"],
                "p_bank_account_id": data["bank_account_id"],
                "p_user_id": data["user_id"],
                "p_account_id": data["account_id"],
                "p_to_account_id": data["to_account_id"],
                "p_category_id": data["category_id"],
                "p_amount": data["amount"],
                "p_transaction_type": data["transaction_type"],
                "p_raw_description": data["raw_description"],
                "p_clean_description": data["clean_description"],
                "p_category_predicted": data["category_predicted"],
                "p_confidence_score": data["confidence_score"],
                "p_is_verified": data["is_verified"],
                "p_transaction_date": data["transaction_date"],
                "p_external_ref": data["external_ref"],
                "p_sepay_id": data["sepay_id"],
                "p_accumulated": data["accumulated"],
            },
        ).execute()
        if not result.data:
            return None, "ignored"
        row = result.data[0]
        tx_id = int(row["transaction_id"]) if row.get("transaction_id") else None
        return tx_id, str(row.get("status", "created"))
