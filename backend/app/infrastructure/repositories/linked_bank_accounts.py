"""Supabase repository for bank links, under the user's own session."""

from supabase import Client


class SupabaseBankLinkRepository:
    def __init__(self, client: Client, user_id: str) -> None:
        self.client = client
        self.user_id = user_id

    def wallet_in_use(self, account_id: int) -> bool:
        result = (
            self.client.table("accounts")
            .select("id, is_archived")
            .eq("user_id", self.user_id)
            .eq("id", account_id)
            .limit(1)
            .execute()
        )
        return bool(result.data) and not result.data[0]["is_archived"]

    def list(self) -> list[dict]:
        return (
            self.client.table("linked_bank_accounts")
            .select("*")
            .eq("user_id", self.user_id)
            .order("created_at", desc=True)
            .execute()
            .data
        )

    def create(self, data: dict) -> dict:
        return (
            self.client.table("linked_bank_accounts")
            .insert({**data, "user_id": self.user_id})
            .execute()
            .data[0]
        )

    def update(self, link_id: int, changes: dict) -> dict | None:
        result = (
            self.client.table("linked_bank_accounts")
            .update(changes)
            .eq("user_id", self.user_id)
            .eq("id", link_id)
            .execute()
        )
        return result.data[0] if result.data else None

    def delete(self, link_id: int) -> bool:
        result = (
            self.client.table("linked_bank_accounts")
            .delete()
            .eq("user_id", self.user_id)
            .eq("id", link_id)
            .execute()
        )
        return bool(result.data)
