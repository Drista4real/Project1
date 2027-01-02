"""Remaining plan budget derived from the user's confirmed transactions.

The purchase impact tool must not estimate a balance. This adapter reads the
plan's own budget and the money the user actually recorded spending inside the
plan window, so the remaining amount is a fact rather than a guess. When the
plan has no allocation rows the balance is unknown and the caller reports
`INSUFFICIENT_DATA` instead of inventing a number (ADR 0009).
"""

from collections.abc import Callable
from datetime import UTC, date, datetime, time
from decimal import Decimal

from supabase import Client

from app.domain.budget_plan import (
    LOCAL_TIMEZONE,
    BudgetPlan,
    RemainingBalanceSource,
    SpendingSnapshot,
    exempt_fixed_expenses,
    local_date,
    plan_window_bounds,
)

#: Rows asked for per page; PostgREST returns at most 1000 by default.
_PAGE_SIZE = 1000


def _postgrest_moment(moment: datetime) -> str:
    """An aware moment as UTC ending in ``Z``; a ``+`` would need URL encoding."""
    return moment.astimezone(UTC).isoformat().replace("+00:00", "Z")


class SupabasePlanBalanceSource(RemainingBalanceSource):
    """Read how much of the plan is left, from real spending."""

    def __init__(
        self,
        client: Client,
        user_id: str,
        clock: Callable[[], datetime] | None = None,
    ) -> None:
        self.client = client
        self.user_id = user_id
        # The preview moment; current_day from the caller cannot be trusted.
        self.clock = clock or (lambda: datetime.now(LOCAL_TIMEZONE))

    def remaining_balance(self, plan: BudgetPlan, day_index: int) -> Decimal | None:
        """Return the money left in the plan on a given day.

        The plan grants a spendable budget over its window. The money already
        used is the confirmed spending recorded from 00:00 of the start day in
        Vietnam up to the preview moment, so the remainder is the grant minus
        what the user really spent. Spending beyond the grant gives a negative
        remainder, the size of the deficit.
        """
        if day_index < 1 or day_index > plan.duration_days:
            return None
        snapshot = self.spending_snapshot(plan)
        return snapshot.remaining_balance if snapshot is not None else None

    def spending_snapshot(self, plan: BudgetPlan) -> SpendingSnapshot | None:
        """R, the marked fixed expenses and today's spending, from one read.

        The window is E's, so M and today's spending count only inside it,
        as ``confirm_goal_plan_proposal`` counts them (ADR 0018).
        """
        if not self._has_allocations(plan.id):
            return None
        as_of = self.clock()
        start, end = plan_window_bounds(plan.start_date, plan.duration_days, as_of)
        # The pages of E agree with each other and with the plan read beside
        # them through the finance revision the service reads around all of
        # them (read_stably, ADR 0013), not here.
        rows = self._expenses(start, end) if start < end else []
        today_start = datetime.combine(local_date(as_of), time(), LOCAL_TIMEZONE)
        return spending_snapshot(rows, plan, today_start)

    def _has_allocations(self, plan_id: int) -> bool:
        """Report whether the plan has a daily projection to read."""
        result = (
            self.client.table("daily_allocations")
            .select("day_index")
            .eq("plan_id", plan_id)
            .limit(1)
            .execute()
        )
        return bool(result.data)

    def expenses_between(self, start: date, end: date) -> list[dict]:
        """The owner's ledger expenses from ``start`` up to ``end``."""
        result = (
            self.client.table("transactions")
            .select("amount, transaction_date, categories(name)")
            .eq("user_id", self.user_id)
            .eq("transaction_type", "expense")
            .gte("transaction_date", start.isoformat())
            .lt("transaction_date", end.isoformat())
            .order("transaction_date")
            .execute()
        )
        return result.data or []

    def _expenses(self, start: datetime, end: datetime) -> list[dict]:
        """The owner's expenses inside ``[start, end)``, every page of them.

        No ``created_at`` bound: it is stamped by the database clock, which
        this host's moment cannot bound (ADR 0013); the caller checks the
        finance revision instead.
        """
        return ledger_rows(
            self.client,
            self.user_id,
            "expense",
            "id, amount, fixed_expense_plan_id, transaction_date",
            start,
            end,
        )


def ledger_rows(
    client: Client,
    user_id: str,
    kind: str,
    columns: str,
    start: datetime,
    end: datetime,
) -> list[dict]:
    """The owner's ``kind`` transactions in ``[start, end)``, every page of them.

    ``columns`` must name ``id`` and ``transaction_date``, which page the read.
    The bounds are sent as UTC moments, so the result does not depend on the
    TimeZone of the database session.
    """
    rows: list[dict] = []
    cursor: dict | None = None
    while True:
        # PostgREST caps a response, so pages continue after the last
        # (transaction_date, id) read.
        query = (
            client.table("transactions")
            .select(columns, count="exact")
            .eq("user_id", user_id)
            .eq("transaction_type", kind)
            .gte("transaction_date", _postgrest_moment(start))
            .lt("transaction_date", _postgrest_moment(end))
        )
        if cursor is not None:
            moment = _postgrest_moment(
                datetime.fromisoformat(str(cursor["transaction_date"]))
            )
            query = query.or_(
                f'transaction_date.gt."{moment}",'
                f'and(transaction_date.eq."{moment}",id.gt.{cursor["id"]})'
            )
        result = query.order("transaction_date").order("id").limit(_PAGE_SIZE).execute()
        page = result.data or []
        rows.extend(page)
        # The count covers the rows after the cursor, so a page holding
        # all of them is the last; without a count, an empty page is.
        if not page or (result.count is not None and len(page) >= result.count):
            return rows
        cursor = page[-1]


def spending_snapshot(
    rows: list[dict], plan: BudgetPlan, today_start: datetime
) -> SpendingSnapshot:
    """R, M and today's spending of ``plan`` from the expenses of its window.

    E = total − min(M, fixed). A marker for another plan is ordinary spending
    of this one. Today's spending leaves out the marked rows, which E does
    not count as spending either.
    """

    def total(rows: list[dict]) -> Decimal:
        return sum((Decimal(str(row["amount"])) for row in rows), Decimal("0"))

    def marked(row: dict) -> bool:
        return row.get("fixed_expense_plan_id") == plan.id

    def today(row: dict) -> bool:
        moment = datetime.fromisoformat(str(row["transaction_date"]))
        return (moment if moment.tzinfo else moment.replace(tzinfo=UTC)) >= today_start

    marked_fixed = total([row for row in rows if marked(row)])
    spent = exempt_fixed_expenses(total(rows), marked_fixed, plan.fixed_expenses)
    return SpendingSnapshot(
        remaining_balance=plan.spendable_budget - spent,
        marked_fixed=marked_fixed,
        today_spent=total([row for row in rows if today(row) and not marked(row)]),
    )
