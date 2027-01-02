"""Read the owner's data and run the month-end forecast formula (ADR 0022)."""

from datetime import date, timedelta
from decimal import Decimal
from typing import Protocol

from app.domain.month_end_forecast import (
    FLEXIBLE_WINDOW_DAYS,
    MonthEndForecast,
    MonthEndForecastInputs,
    average_daily_spending,
    forecast_month_end,
)
from app.domain.recurring_items import (
    LedgerEntry,
    RecurringItem,
    expected_income,
    month_bounds,
    settle_month,
    unpaid_expenses,
)


class MonthEndForecastSource(Protocol):
    """The reads the forecast needs, scoped to one owner."""

    def total_balance(self) -> Decimal:
        """The sum of the wallets included in the total (ADR 0005)."""
        ...

    def savings_target(self) -> Decimal:
        """The profile's monthly savings target; missing means zero."""
        ...

    def first_entry_day(self) -> date | None:
        """The Vietnam day of the owner's oldest transaction of any kind."""
        ...

    def recurring_items(self, kind: str) -> list[RecurringItem]:
        """The owner's active recurring items of one kind."""
        ...

    def entries(self, kind: str, start: date, end: date) -> list[LedgerEntry]:
        """The owner's ``kind`` transactions from ``start`` through ``end``."""
        ...


class MonthEndForecastService:
    """Collect the inputs of the forecast and apply the formula."""

    def __init__(self, source: MonthEndForecastSource) -> None:
        self.source = source

    def load(self, today: date) -> MonthEndForecast:
        """Forecast the month of ``today``, a Vietnam calendar day."""
        month_start, month_end = month_bounds(today)
        window_start = today - timedelta(days=FLEXIBLE_WINDOW_DAYS)

        # Whole months are read, so every month of the window is matched
        # against all of its entries, not only those inside the window.
        bills = self.source.recurring_items("expense")
        spending = self.source.entries(
            "expense", window_start.replace(day=1), month_end
        )
        months = {month_bounds(entry.day)[0] for entry in spending} | {month_start}
        settlements = {month: settle_month(bills, spending, month) for month in months}
        fixed_ids = frozenset().union(*(s.entry_ids for s in settlements.values()))

        incomes = self.source.recurring_items("income")
        received = self.source.entries("income", month_start, month_end)

        days_with_data = self._days_with_data(today)
        flexible = sum(
            (
                entry.amount
                for entry in spending
                if window_start <= entry.day < today
                and not entry.marked_fixed
                and entry.id not in fixed_ids
            ),
            Decimal(0),
        )
        return forecast_month_end(
            MonthEndForecastInputs(
                total_balance=self.source.total_balance(),
                expected_income=expected_income(
                    incomes,
                    settle_month(incomes, received, today, by_category=True),
                    today,
                ),
                unpaid_fixed_expenses=unpaid_expenses(
                    bills, settlements[month_start], today
                ),
                average_daily_flexible_spending=average_daily_spending(
                    flexible, days_with_data
                ),
                savings_target=self.source.savings_target(),
                days_left=(month_end - today).days + 1,
                days_with_data=days_with_data,
            )
        )

    def _days_with_data(self, today: date) -> int:
        """Full days since the first transaction, at most the window.

        Today is not over, so it is not a day of data yet.
        """
        first = self.source.first_entry_day()
        if first is None:
            return 0
        return min(max((today - first).days, 0), FLEXIBLE_WINDOW_DAYS)
