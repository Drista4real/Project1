"""Deterministic budget-plan domain for the four-pillar envelope model.

The engine never asks a language model for an amount. Every number in this
module is derived from validated inputs with fixed decimal arithmetic so the
same inputs always produce the same plan, rebalance proposal and impact level.

Vocabulary follows the shared glossary: a *budget plan* projects daily
allocations, while `public.budgets` stays the only source of truth about
envelope limits.
"""

import re
from datetime import UTC, date, datetime, time, timedelta
from decimal import Decimal
from typing import Protocol
from uuid import UUID
from zoneinfo import ZoneInfo

from pydantic import BaseModel, ConfigDict

from app.domain.budget_models import (
    GROUP_PILLARS,
    PLAN_GROUPS,
    BudgetPlan,
    BudgetPlanCreateInput,
    DailyAllocation,
    EnvelopeCapacity,
    GroupKey,
    GroupRatios,
    Pillar,
    PlanAllocation,
    PlanEvent,
    PlanGroup,
    PlanStatus,
    PlanTotals,
    quantize_money,
)
from app.domain.budget_rebalance import (
    CUT_ORDER,
    LARGE_PURCHASE_BUDGET_SHARE,
    LARGE_PURCHASE_DAILY_MULTIPLE,
    LARGE_PURCHASE_POLICY,
    OPTION_APPLY,
    OPTION_APPLY_BELOW_FLOOR,
    OPTION_CANCEL,
    PROPOSAL_ALGORITHM_VERSION,
    ImpactLevel,
    ProposalDraft,
    ProposalLevel,
    PurchaseImpactRequest,
    PurchaseImpactResult,
    RebalanceInfeasible,
    RebalanceProposal,
    RebalanceResult,
    RebalanceReview,
    RiskLevel,
    StoredProposal,
    allocation_must_shrink,
    evaluate_purchase_impact,
    is_expensive_purchase,
    propose_rebalance,
)
from app.domain.budget_setup import (
    MIN_PLAN_DAYS,
    NextIncome,
    PlanSpendingSource,
    SetupDefaults,
    SetupDefaultsSource,
    SetupFixedExpense,
    next_income_date,
)

# Keep the budget domain's public imports stable for callers.
__all__ = [
    "BudgetPlan",
    "BudgetPlanCreateInput",
    "BudgetPlanRepository",
    "CUT_ORDER",
    "DailyAllocation",
    "EnvelopeCapacity",
    "GROUP_PILLARS",
    "GroupKey",
    "GroupRatios",
    "ImpactLevel",
    "LARGE_PURCHASE_BUDGET_SHARE",
    "LARGE_PURCHASE_DAILY_MULTIPLE",
    "LARGE_PURCHASE_POLICY",
    "LOCAL_TIMEZONE",
    "MIN_PLAN_DAYS",
    "NextIncome",
    "OPEN_PLAN_STATUSES",
    "OPTION_APPLY",
    "OPTION_APPLY_BELOW_FLOOR",
    "OPTION_CANCEL",
    "PLAN_GROUPS",
    "PROPOSAL_ALGORITHM_VERSION",
    "Pillar",
    "PlanAllocation",
    "PlanEvent",
    "PlanGroup",
    "PlanSpendingSource",
    "PlanStatus",
    "PlanTotals",
    "ProposalDraft",
    "ProposalLevel",
    "PurchaseImpactRequest",
    "PurchaseImpactResult",
    "RebalanceInfeasible",
    "RebalanceProposal",
    "RebalanceResult",
    "RebalanceReview",
    "RemainingBalanceSource",
    "RiskLevel",
    "SetupDefaults",
    "SetupDefaultsSource",
    "SetupFixedExpense",
    "SpendingSnapshot",
    "SpendingSnapshotSource",
    "StoredProposal",
    "allocation_must_shrink",
    "compute_plan_totals",
    "current_moment",
    "daily_survival_floor",
    "evaluate_purchase_impact",
    "exempt_fixed_expenses",
    "group_for_category",
    "is_expensive_purchase",
    "is_plan_expired",
    "local_date",
    "local_today",
    "next_income_date",
    "plan_day",
    "plan_end_date",
    "plan_window_bounds",
    "propose_rebalance",
    "quantize_money",
    "select_current_plan",
    "spending_by_day_and_group",
    "with_recorded_spending",
]


class BudgetPlanRepository(Protocol):
    """Persistence port for budget plans."""

    def create(self, data: BudgetPlanCreateInput) -> BudgetPlan:
        """Store a plan; the database computes its daily rows (ADR 0017)."""
        ...

    def get(self, plan_id: int) -> BudgetPlan: ...

    def list_plans(self, active_only: bool, limit: int, offset: int) -> dict: ...

    def expire_overdue(self) -> int:
        """Expire the owner's overdue open plans on the database's clock."""
        ...

    def allocations(self, plan_id: int) -> list[DailyAllocation]: ...

    def groups_on(self, plan_id: int, day: date) -> tuple[PlanGroup, ...]: ...

    def events(self, plan_id: int) -> list[PlanEvent]: ...

    def envelope_capacity(self, month: date) -> dict[str, EnvelopeCapacity]: ...

    def finance_revision(self) -> int: ...

    def create_proposal(self, draft: ProposalDraft) -> StoredProposal: ...

    def confirm_proposal(
        self,
        proposal_id: UUID,
        option_id: str,
        confirmation_message_id: int,
        idempotency_key: UUID,
    ) -> RebalanceResult:
        """Apply a stored proposal the user tapped; the database recomputes it."""
        ...

    def wallet(self, account_id: int) -> dict | None:
        """The owner's wallet (id, name, is_archived), or None when not theirs."""
        ...

    def wallets(self) -> list[dict]:
        """The owner's wallets in use (id, name), oldest first."""
        ...

    def goal(self, goal_id: int) -> dict | None:
        """The owner's saving goal, or None when it is not theirs."""
        ...

    def goals_in_progress(self) -> list[dict]:
        """The owner's goals in progress (id, name), the newest first."""
        ...

    def confirm_goal_proposal(
        self,
        proposal_id: UUID,
        option_id: str,
        confirmation_message_id: int,
        idempotency_key: UUID,
    ) -> dict:
        """Apply a goal plan the user tapped; returns the database's receipt."""
        ...


class RemainingBalanceSource(Protocol):
    """Provides the money left on a given plan day, or `None` when unknown."""

    def remaining_balance(self, plan: BudgetPlan, day_index: int) -> Decimal | None: ...


class SpendingSnapshot(BaseModel):
    """What a goal plan reads of the current plan's spending (ADR 0018).

    The three figures come from one read of the expenses in the plan's
    window, as ``confirm_goal_plan_proposal`` reads them.
    """

    model_config = ConfigDict(extra="forbid")

    #: R = B_spendable − E.
    remaining_balance: Decimal
    #: M: the expenses in the window marked as this plan's fixed expenses.
    marked_fixed: Decimal
    #: The expenses dated today in the window, less those marked.
    today_spent: Decimal


class SpendingSnapshotSource(Protocol):
    """Reads a plan's spending once, or `None` when the plan has no rows."""

    def spending_snapshot(self, plan: BudgetPlan) -> SpendingSnapshot | None: ...


def exempt_fixed_expenses(
    total_expense: Decimal, marked_fixed: Decimal, fixed_expenses: Decimal
) -> Decimal:
    """Return the plan spending E: E = total − min(M, fixed_expenses).

    The plan already deducted its fixed expenses from the spendable budget,
    so the expenses the user marked as those fixed expenses are not counted
    again, but never more than the plan deducted: the excess is spending.
    """
    return total_expense - min(marked_fixed, fixed_expenses)


def daily_survival_floor(
    fixed_expenses: Decimal,
    duration_days: int,
    override: Decimal | None = None,
) -> Decimal:
    """The plan's stored daily floor; a purchase is below it when A < floor x n."""
    if override is not None:
        return quantize_money(override)
    return quantize_money(fixed_expenses / duration_days)


def compute_plan_totals(
    *,
    total_income: Decimal,
    fixed_expenses: Decimal,
    savings_target: Decimal,
    duration_days: int,
    group_ratios: GroupRatios,
    survival_floor_override: Decimal | None = None,
) -> PlanTotals:
    """Derive the spendable budget, daily allowance and group split."""
    spendable = total_income - fixed_expenses - savings_target
    if spendable <= 0:
        raise ValueError("Total income must exceed fixed expenses plus savings target")
    daily_allowance = quantize_money(spendable / duration_days)
    group_totals: dict[str, Decimal] = {}
    for group_key in ("food", "transport"):
        ratio = getattr(group_ratios, group_key)
        group_totals[group_key] = quantize_money(spendable * ratio / 100)
    # The remainder lands on the last group so the split always sums exactly.
    group_totals["lifestyle"] = quantize_money(
        spendable - group_totals["food"] - group_totals["transport"]
    )
    groups = tuple(
        PlanGroup(
            group_key=group_key,  # type: ignore[arg-type]
            pillar=GROUP_PILLARS[group_key],
            daily_amount=quantize_money(group_totals[group_key] / duration_days),
            total_amount=group_totals[group_key],
        )
        for group_key in PLAN_GROUPS
    )
    return PlanTotals(
        spendable_budget=quantize_money(spendable),
        daily_allowance=daily_allowance,
        survival_floor=daily_survival_floor(
            fixed_expenses, duration_days, survival_floor_override
        ),
        groups=groups,
    )


#: The day of a ledger expense is the user's local day (the app is Vietnamese).
LOCAL_TIMEZONE = ZoneInfo("Asia/Ho_Chi_Minh")


def plan_window_bounds(
    start_date: date, duration_days: int, as_of: datetime
) -> tuple[datetime, datetime]:
    """Return the half-open window ``[start, end)`` of plan spending E.

    The window opens at 00:00 of ``start_date`` in Vietnam and closes at the
    preview moment ``as_of`` or at 00:00 after the last plan day, whichever
    comes first. A preview before the plan gives an empty window
    (``start == end``). Both bounds carry a timezone; a naive ``as_of`` is
    rejected because its moment is unknown.
    """
    if as_of.utcoffset() is None:
        raise ValueError("as_of must carry a timezone")
    start = datetime.combine(start_date, time.min, tzinfo=LOCAL_TIMEZONE)
    plan_end = datetime.combine(
        start_date + timedelta(days=duration_days), time.min, tzinfo=LOCAL_TIMEZONE
    )
    return start, max(start, min(as_of, plan_end))


#: The statuses of a plan that is still running and may be the current plan.
OPEN_PLAN_STATUSES: tuple[PlanStatus, ...] = ("ACTIVE", "REBALANCED")


def local_date(moment: datetime) -> date:
    """Return the Vietnam calendar day of a moment; a naive moment is rejected."""
    if moment.utcoffset() is None:
        raise ValueError("moment must carry a timezone")
    return moment.astimezone(LOCAL_TIMEZONE).date()


def current_moment() -> datetime:
    """Now, as an aware moment; a request reads it once and passes it on."""
    return datetime.now(UTC)


def local_today() -> date:
    """Return today's calendar day in Vietnam."""
    return local_date(datetime.now(UTC))


def plan_end_date(start_date: date, duration_days: int) -> date:
    """Return the last day of a plan; the plan is still valid on that day."""
    return start_date + timedelta(days=duration_days - 1)


def plan_day(plan: BudgetPlan, today: date) -> int:
    """Return the plan day of a Vietnam day; day 1 is ``start_date``."""
    return (today - plan.start_date).days + 1


def is_plan_expired(plan: BudgetPlan, today: date) -> bool:
    """Whether ``today`` (a Vietnam day) is after the plan's last day."""
    return today > plan_end_date(plan.start_date, plan.duration_days)


def select_current_plan(plans: list[BudgetPlan], today: date) -> BudgetPlan | None:
    """Choose the one current plan, or ``None``.

    Only an open plan that has started and has not expired qualifies; the
    latest ``start_date`` wins and the larger id breaks a tie.
    """
    candidates = [
        plan
        for plan in plans
        if plan.status in OPEN_PLAN_STATUSES
        and plan.start_date <= today
        and not is_plan_expired(plan, today)
    ]
    return max(candidates, key=lambda plan: (plan.start_date, plan.id), default=None)


def group_for_category(name: str | None) -> GroupKey:
    """The planning group an expense category spends from."""
    words = set(re.findall(r"\w+", (name or "").lower()))
    if words & {"ăn", "uống", "chợ", "cơm"}:
        return "food"
    if words & {"xăng", "xe", "giao", "taxi", "grab"}:
        return "transport"
    return "lifestyle"


def spending_by_day_and_group(rows: list[dict]) -> dict[tuple[date, str], Decimal]:
    """Sum ledger expenses by the user's local day and planning group."""
    totals: dict[tuple[date, str], Decimal] = {}
    for row in rows:
        moment = datetime.fromisoformat(str(row["transaction_date"]))
        if moment.tzinfo is None:
            moment = moment.replace(tzinfo=UTC)
        day = moment.astimezone(LOCAL_TIMEZONE).date()
        category = row.get("categories") or {}
        key = (day, group_for_category(category.get("name")))
        totals[key] = totals.get(key, Decimal("0")) + Decimal(str(row["amount"]))
    return totals


def with_recorded_spending(
    allocations: list[DailyAllocation],
    spending: dict[tuple[date, str], Decimal],
) -> list[DailyAllocation]:
    """Replace each row's spending with what the ledger recorded.

    The ledger already holds a confirmed chat purchase, so the stored
    ``actual_spent`` is replaced, not added to. Spending in a group a day has
    no row for falls on that day's last row so no expense is lost.
    """
    spent = {
        key: Decimal("0") for key in ((a.alloc_date, a.group_key) for a in allocations)
    }
    last_of_day = {a.alloc_date: (a.alloc_date, a.group_key) for a in allocations}
    for (day, group), amount in spending.items():
        key = (day, group) if (day, group) in spent else last_of_day.get(day)
        if key is not None:
            spent[key] += amount
    return [
        allocation.model_copy(
            update={
                "actual_spent": spent[(allocation.alloc_date, allocation.group_key)]
            }
        )
        for allocation in allocations
    ]
