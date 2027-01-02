"""Manage the user's bank links."""

from app.domain.linked_bank_accounts import (
    BankLinkData,
    BankLinkError,
    BankLinkRepository,
)


def _clean_name(name: str | None) -> str | None:
    return (name or "").strip() or None


class BankLinkService:
    def __init__(self, repository: BankLinkRepository) -> None:
        self.repository = repository

    def _require_wallet(self, account_id: int) -> None:
        if not self.repository.wallet_in_use(account_id):
            raise BankLinkError(422, "Account is unavailable")

    def list(self) -> list[dict]:
        """The user's links, newest first."""
        return self.repository.list()

    def create(self, data: BankLinkData) -> dict:
        """Add an unverified link; the database issues its verification code."""
        self._require_wallet(data.account_id)
        return self.repository.create(
            {**data.model_dump(), "account_name": _clean_name(data.account_name)}
        )

    def update(self, link_id: int, changes: dict) -> dict:
        """Change the wallet, the label or the on/off state."""
        if "account_id" in changes:
            self._require_wallet(changes["account_id"])
        if "account_name" in changes:
            changes = {**changes, "account_name": _clean_name(changes["account_name"])}
        link = self.repository.update(link_id, changes)
        if link is None:
            raise BankLinkError(404, "Linked bank account not found")
        return link

    def delete(self, link_id: int) -> None:
        """Remove the link. Recorded transactions stay."""
        if not self.repository.delete(link_id):
            raise BankLinkError(404, "Linked bank account not found")
