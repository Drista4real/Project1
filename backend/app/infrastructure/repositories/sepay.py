"""Supabase repository adapter for SePay webhook ingestion."""

from postgrest.exceptions import APIError
from supabase import Client

from app.domain.sepay import CategoryCandidate, LinkedBankAccount


class SupabaseSepayRepository:
    def __init__(self, client: Client):
        self.client = client

    def find_linked_account(
        self, account_number: str, *, provider: str = "sepay"
    ) -> LinkedBankAccount | None:
        result = (
            self.client.table("linked_bank_accounts")
            .select("id, user_id, account_id, bank_code, account_number")
            .eq("provider", provider)
            .eq("account_number", account_number)
            .eq("is_active", True)
            .limit(1)
            .execute()
        )
        if not result.data:
            return None
        row = result.data[0]
        return LinkedBankAccount(
            id=int(row["id"]),
            user_id=str(row["user_id"]),
            account_id=int(row["account_id"]),
            bank_code=str(row["bank_code"]),
            account_number=str(row["account_number"]),
        )

    def list_user_linked_accounts(
        self, user_id: str, *, provider: str = "sepay"
    ) -> list[LinkedBankAccount]:
        result = (
            self.client.table("linked_bank_accounts")
            .select("id, user_id, account_id, bank_code, account_number")
            .eq("provider", provider)
            .eq("user_id", user_id)
            .eq("is_active", True)
            .execute()
        )
        return [
            LinkedBankAccount(
                id=int(row["id"]),
                user_id=str(row["user_id"]),
                account_id=int(row["account_id"]),
                bank_code=str(row["bank_code"]),
                account_number=str(row["account_number"]),
            )
            for row in result.data
        ]

    def transaction_exists(self, external_ref: str) -> bool:
        result = (
            self.client.table("transactions")
            .select("id")
            .eq("external_ref", external_ref)
            .limit(1)
            .execute()
        )
        return bool(result.data)

    def list_categories(self, user_id: str) -> list[CategoryCandidate]:
        result = (
            self.client.table("categories")
            .select("id, name, is_income, pillar")
            .or_(f"user_id.is.null,user_id.eq.{user_id}")
            .execute()
        )
        return [
            CategoryCandidate(
                id=int(row["id"]),
                name=str(row["name"]),
                is_income=bool(row["is_income"]),
                pillar=row.get("pillar"),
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
