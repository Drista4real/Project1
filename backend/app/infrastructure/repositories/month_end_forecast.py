"""The reads of the month-end forecast, scoped to one owner."""

from datetime import UTC, date, datetime, time, timedelta
from decimal import Decimal

from supabase import Client

from app.domain.budget_plan import LOCAL_TIMEZONE, local_date
from app.domain.recurring_items import LedgerEntry, RecurringItem
from app.infrastructure.repositories.plan_balance import ledger_rows
from app.infrastructure.repositories.setup_defaults import (
    SupabaseSetupDefaultsSource,
    active_recurring,
)


def _vietnam_day(moment: str) -> date:
    """The Vietnam day of a stored moment; one without an offset is UTC."""
    parsed = datetime.fromisoformat(moment)
    return local_date(parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC))


def _midnight(day: date) -> datetime:
    """The moment ``day`` starts in Vietnam."""
    return datetime.combine(day, time.min, tzinfo=LOCAL_TIMEZONE)


class SupabaseMonthEndForecastSource:
    """Read wallets, the profile, recurring items and the ledger."""

    def __init__(self, client: Client, user_id: str) -> None:
        self.client = client
        self.user_id = user_id
        self.setup = SupabaseSetupDefaultsSource(client, user_id)

    def total_balance(self) -> Decimal:
        """The sum of the wallets included in the total (ADR 0005)."""
        return Decimal(self.setup.available_balance())

    def savings_target(self) -> Decimal:
        """The profile's monthly savings target; missing means zero."""
        return Decimal(str(self.setup.profile().get("monthly_savings_target") or 0))

    def first_entry_day(self) -> date | None:
        """The Vietnam day of the owner's oldest transaction of any kind."""
        rows = (
            self.client.table("transactions")
            .select("transaction_date")
            .eq("user_id", self.user_id)
            .order("transaction_date")
            .limit(1)
            .execute()
            .data
        )
        return _vietnam_day(rows[0]["transaction_date"]) if rows else None

    def recurring_items(self, kind: str) -> list[RecurringItem]:
        """The owner's active recurring items of one kind."""
        rows = (
            active_recurring(
                self.client,
                self.user_id,
                kind,
                "id,description,amount,category_id,frequency,"
                "start_date,next_execution_date,end_date",
            )
            .order("id")
            .execute()
            .data
            or []
        )
        return [
            RecurringItem(
                id=row["id"],
                description=row["description"],
                amount=Decimal(str(row["amount"])),
                category_id=row["category_id"],
                frequency=row["frequency"],
                start_date=date.fromisoformat(row["start_date"]),
                next_date=date.fromisoformat(row["next_execution_date"]),
                end_date=(
                    date.fromisoformat(row["end_date"]) if row["end_date"] else None
                ),
            )
            for row in rows
        ]

    def entries(self, kind: str, start: date, end: date) -> list[LedgerEntry]:
        """The owner's ``kind`` transactions from ``start`` through ``end``."""
        rows = ledger_rows(
            self.client,
            self.user_id,
            kind,
            "id, amount, category_id, clean_description, raw_description, "
            "fixed_expense_plan_id, transaction_date",
            _midnight(start),
            _midnight(end + timedelta(days=1)),
        )
        return [
            LedgerEntry(
                id=row["id"],
                amount=Decimal(str(row["amount"])),
                day=_vietnam_day(row["transaction_date"]),
                category_id=row["category_id"],
                notes=tuple(
                    note
                    for note in (row["clean_description"], row["raw_description"])
                    if note
                ),
                marked_fixed=row["fixed_expense_plan_id"] is not None,
            )
            for row in rows
        ]
