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
from decimal import ROUND_HALF_UP, Decimal
from typing import Literal, Protocol
from uuid import UUID
from zoneinfo import ZoneInfo

from pydantic import BaseModel, ConfigDict, Field, model_validator

Pillar = Literal["needs", "wants", "culture", "unexpected"]
GroupKey = Literal["food", "transport", "lifestyle", "other"]
PlanStatus = Literal[
    "COLLECTING",
    "READY",
    "ACTIVE",
    "REBALANCED",
    "EXPIRED",
    "CANCELLED",
]
ImpactLevel = Literal[
    "SAFE",
    "WARNING_REBALANCE_NEEDED",
    "CRITICAL_DANGER",
    "INSUFFICIENT_DATA",
]

#: Where the capacity after a purchase stands against the survival floor.
RiskLevel = Literal["NORMAL", "BELOW_FLOOR"]

CONFIG_VERSION = "budget-engine-v1"

#: The large purchase policy: P >= 10% x B_spendable or P >= 3 x D_current.
LARGE_PURCHASE_POLICY = "large-purchase-v1"
LARGE_PURCHASE_BUDGET_SHARE = Decimal("0.10")
LARGE_PURCHASE_DAILY_MULTIPLE = 3

#: Default share of the spendable budget per planning group.
DEFAULT_GROUP_RATIOS: dict[str, int] = {
    "food": 60,
    "transport": 15,
    "lifestyle": 25,
}

#: Pillars the engine may reduce, in the order the engine reduces them.
CUT_ORDER: tuple[Pillar, ...] = ("wants", "culture", "unexpected")

#: Minimum consecutive daily balances required before a forecast is trusted.
MIN_BALANCE_POINTS = 8

_CENTS = Decimal("0.01")

#: Every planning group belongs to exactly one envelope pillar.
GROUP_PILLARS: dict[str, Pillar] = {
    "food": "needs",
    "transport": "needs",
    "lifestyle": "wants",
    "other": "unexpected",
}

#: Planning groups created for every new plan, in a stable order.
PLAN_GROUPS: tuple[str, ...] = ("food", "transport", "lifestyle")


def quantize_money(value: Decimal) -> Decimal:
    """Round a money amount to two decimals, half away from zero."""
    return value.quantize(_CENTS, rounding=ROUND_HALF_UP)


class RebalanceInfeasible(ValueError):
    """Raised when no valid allocation can absorb the requested purchase."""


class GroupRatios(BaseModel):
    """Percentage split of the spendable budget across planning groups."""

    model_config = ConfigDict(extra="forbid")

    food: int = Field(default=60, ge=0, le=100)
    transport: int = Field(default=15, ge=0, le=100)
    lifestyle: int = Field(default=25, ge=0, le=100)

    @model_validator(mode="after")
    def validate_total(self):
        if self.food + self.transport + self.lifestyle != 100:
            raise ValueError("Group ratios must add up to 100")
        return self


class BudgetPlanCreateInput(BaseModel):
    """Validated inputs required to build a plan."""

    model_config = ConfigDict(extra="forbid")

    title: str = Field(default="Kế hoạch chi tiêu", min_length=1, max_length=120)
    total_income: Decimal = Field(ge=0, max_digits=15, decimal_places=2)
    duration_days: int = Field(ge=1, le=365)
    savings_target: Decimal = Field(
        default=Decimal("0"), ge=0, max_digits=15, decimal_places=2
    )
    fixed_expenses: Decimal = Field(
        default=Decimal("0"), ge=0, max_digits=15, decimal_places=2
    )
    survival_floor_override: Decimal | None = Field(
        default=None, ge=0, max_digits=15, decimal_places=2
    )
    group_ratios: GroupRatios = Field(default_factory=GroupRatios)
    start_date: date = Field(default_factory=date.today)
    idempotency_key: UUID | None = None


class PlanGroup(BaseModel):
    """One planning group inside a plan."""

    model_config = ConfigDict(extra="forbid")

    group_key: GroupKey
    pillar: Pillar
    daily_amount: Decimal
    total_amount: Decimal


class PlanTotals(BaseModel):
    """Deterministic totals derived from validated plan inputs."""

    model_config = ConfigDict(extra="forbid")

    spendable_budget: Decimal
    daily_allowance: Decimal
    survival_floor: Decimal
    groups: tuple[PlanGroup, ...]


class BudgetPlan(BaseModel):
    """A persisted budget plan with its computed allocation."""

    model_config = ConfigDict(extra="forbid")

    id: int
    title: str
    status: PlanStatus
    total_income: Decimal
    duration_days: int
    savings_target: Decimal
    fixed_expenses: Decimal
    start_date: date
    spendable_budget: Decimal
    daily_allowance: Decimal
    survival_floor: Decimal
    plan_version: int
    config_version: str
    groups: tuple[PlanGroup, ...]
    idempotency_key: UUID | None = None
    #: The goal a goal plan sets money aside for (ADR 0018); None otherwise.
    goal_id: int | None = None
    created_at: str | None = None
    updated_at: str | None = None


class DailyAllocation(BaseModel):
    """One group allocation for one day of a plan."""

    model_config = ConfigDict(extra="forbid")

    day_index: int
    alloc_date: date
    group_key: GroupKey
    pillar: Pillar
    amount: Decimal
    actual_spent: Decimal = Decimal("0")


class PlanAllocation(BaseModel):
    """A proposed daily amount for one group, used by rebalance proposals."""

    model_config = ConfigDict(extra="forbid")

    group_key: GroupKey
    pillar: Pillar
    daily_amount: Decimal = Field(ge=0, max_digits=15, decimal_places=2)


class PlanEvent(BaseModel):
    """Audit record of a plan mutation."""

    model_config = ConfigDict(extra="forbid")

    id: int
    plan_id: int
    event_type: str
    #: The proposed allocations and the accepted ones. The engine stores a
    #: list of group allocations, so this is a list rather than a mapping.
    proposal: list = Field(default_factory=list)
    accepted: list = Field(default_factory=list)
    before_state: dict | None = None
    after_state: dict | None = None
    created_at: str | None = None


class EnvelopeCapacity(BaseModel):
    """Configured limits for one pillar, read from `public.budgets`."""

    model_config = ConfigDict(extra="forbid")

    pillar: Pillar
    category_limit_total: Decimal = Decimal("0")
    pillar_envelope: Decimal | None = None
    total_budget: Decimal | None = None

    @property
    def funded(self) -> bool:
        """A pillar with category limits must keep a positive envelope."""
        return self.category_limit_total > 0


class PurchaseImpactRequest(BaseModel):
    """Inputs for the pre-purchase simulation."""

    model_config = ConfigDict(extra="forbid")

    plan_id: int
    current_day: int = Field(ge=1)
    amount: Decimal = Field(gt=0, max_digits=15, decimal_places=2)
    group_key: GroupKey = "lifestyle"
    category: str | None = Field(default=None, max_length=120)


class PurchaseImpactResult(BaseModel):
    """Deterministic verdict for a proposed purchase."""

    model_config = ConfigDict(extra="forbid")

    level: ImpactLevel
    plan_id: int
    daily_allowance_now: Decimal
    daily_allowance_after: Decimal | None = None
    survival_floor: Decimal
    #: n, the plan days left including the day of the purchase.
    remaining_days: int
    reason: str
    #: A label inviting a review; it never decides whether the user may buy.
    is_expensive: bool
    large_purchase_policy: str = LARGE_PURCHASE_POLICY
    #: R = B_spendable - E before the purchase, never clamped to zero.
    remaining_balance: Decimal | None = None
    #: D_capacity = (R - P) / n.
    daily_capacity: Decimal | None = None
    risk_level: RiskLevel | None = None
    #: Whether A = R - P is below today's daily allocation over n days.
    needs_rebalance: bool | None = None
    #: The finance revision R was read at; unknown until revisions exist.
    source_revision: int | None = None


class RebalanceResult(BaseModel):
    """Outcome of a confirmed rebalance."""

    model_config = ConfigDict(extra="forbid")

    plan_id: int
    plan_version: int
    rebalanced: bool
    before: dict[str, Decimal]
    after: dict[str, Decimal]
    daily_allowance_before: Decimal
    daily_allowance_after: Decimal
    survival_floor: Decimal
    transaction_id: int | None = None
    warnings: tuple[str, ...] = ()


class RebalanceProposal(BaseModel):
    """A deterministic rebalance proposal for the remaining days of a plan."""

    model_config = ConfigDict(extra="forbid")

    allocations: tuple[PlanAllocation, ...]
    daily_allowance_before: Decimal
    daily_allowance_after: Decimal
    remaining_days: int
    #: A = R - P less what the groups are given over the remaining days. A
    #: capacity above the allocation is not handed out; a cut can leave a
    #: rounding remainder of a few cents, below zero as well.
    unallocated_amount: Decimal
    warnings: tuple[str, ...] = ()


#: The rules a stored rebalance proposal was computed with (ADR 0013).
PROPOSAL_ALGORITHM_VERSION = "rebalance-proposal-v1"

#: The level of a rebalance proposal: the simulation's own verdict, or
#: INFEASIBLE when A < 0 or an envelope limit blocks the cut. The enum of
#: the simulation itself does not change.
ProposalLevel = Literal[
    "SAFE", "WARNING_REBALANCE_NEEDED", "CRITICAL_DANGER", "INFEASIBLE"
]

#: Stable choice ids of a proposal; with the proposal id they name one option.
OPTION_APPLY = "APPLY"
OPTION_APPLY_BELOW_FLOOR = "APPLY_BELOW_FLOOR"
OPTION_CANCEL = "CANCEL"


class RebalanceReview(BaseModel):
    """One read of a plan for a purchase: the verdict and, if any, the cut.

    The simulation verdict and the proposal come from the same R, so E is
    read once for both.
    """

    model_config = ConfigDict(extra="forbid")

    plan: BudgetPlan
    current_day: int
    remaining_balance: Decimal
    purchase_amount: Decimal
    impact: PurchaseImpactResult
    proposal: RebalanceProposal | None = None
    infeasible_reason: str | None = None

    @property
    def level(self) -> ProposalLevel:
        return "INFEASIBLE" if self.proposal is None else self.impact.level

    @property
    def remaining_days(self) -> int:
        return self.plan.duration_days - self.current_day + 1

    @property
    def available(self) -> Decimal:
        """A = R - P, unrounded."""
        return self.remaining_balance - self.purchase_amount

    @property
    def below_floor(self) -> bool:
        return self.impact.risk_level == "BELOW_FLOOR"

    @property
    def floor_shortfall(self) -> Decimal:
        """How far A falls short of the survival floor over n days."""
        if not self.below_floor:
            return Decimal("0")
        return quantize_money(
            self.plan.survival_floor * self.remaining_days - self.available
        )


class ProposalDraft(BaseModel):
    """What the backend asks the database to store as a proposal."""

    model_config = ConfigDict(extra="forbid")

    kind: Literal["PURCHASE", "GOAL"] = "PURCHASE"
    plan_id: int
    plan_version: int
    source_revision: int
    local_date: date
    amount: Decimal
    options: list[dict]
    digest: str
    algorithm_version: str = PROPOSAL_ALGORITHM_VERSION
    floor_acknowledgement_required: bool
    idempotency_key: UUID
    request_fingerprint: str
    account_id: int | None = None
    category_id: int | None = None
    group_key: GroupKey | None = None
    description: str | None = None
    chat_session_id: int | None = None
    # A GOAL proposal's goal as the user reviewed it (ADR 0018); no goal id
    # for a goal the confirmation creates.
    goal_id: int | None = None
    goal_name: str | None = None
    goal_target_amount: Decimal | None = None
    goal_current_amount: Decimal | None = None
    goal_target_date: date | None = None
    goal_saved_amount: Decimal | None = None


class StoredProposal(BaseModel):
    """The proposal row the database returned."""

    model_config = ConfigDict(extra="ignore")

    id: UUID
    status: str
    expires_at: datetime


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


class SetupFixedExpense(BaseModel):
    """A recurring expense due before the next income."""

    model_config = ConfigDict(extra="forbid")

    description: str
    amount: Decimal
    next_date: date | None = None


class SetupDefaults(BaseModel):
    """What the server already knows that prefills the monthly setup."""

    model_config = ConfigDict(extra="forbid")

    available_balance: Decimal
    next_income_date: date | None
    next_income_source: Literal["recurring", "payroll_day", "none"]
    next_income_label: str | None
    fixed_expenses: list[SetupFixedExpense]
    monthly_savings_target: Decimal
    has_plans: bool


class PlanSpendingSource(Protocol):
    """The owner's ledger expenses inside a window."""

    def expenses_between(self, start: date, end: date) -> list[dict]: ...


class SetupDefaultsSource(Protocol):
    """The reads the monthly setup needs, scoped to one owner."""

    def available_balance(self) -> str: ...

    def recurring_income(self, after: date) -> list[dict]: ...

    def recurring_expenses(self, start: date, end: date) -> list[dict]: ...

    def profile(self) -> dict: ...

    def has_plans(self) -> bool: ...


#: An income closer than this many days is too near to plan for; the setup
#: plans until the cycle after it instead (docs/monthly-setup/PLAN.md §4).
MIN_PLAN_DAYS = 4


class NextIncome(BaseModel):
    """The day the next fixed income arrives and where that day comes from."""

    model_config = ConfigDict(frozen=True)

    date: date | None
    source: Literal["recurring", "payroll_day", "none"]
    label: str | None = None


def _payroll_dates(after: date, payroll_day: int):
    """Yield the payroll days after ``after``, clamped to short months."""
    year, month = after.year, after.month
    while True:
        first_of_next = date(year + month // 12, month % 12 + 1, 1)
        last = (first_of_next - timedelta(days=1)).day
        candidate = date(year, month, min(payroll_day, last))
        if candidate > after:
            yield candidate
        year, month = first_of_next.year, first_of_next.month


def next_income_date(
    today: date,
    recurring_income: list[tuple[date, str]],
    payroll_day: int | None,
) -> NextIncome:
    """Return the next fixed income at least ``MIN_PLAN_DAYS`` away.

    A recurring income wins over the profile's payroll day; an income due
    sooner than ``MIN_PLAN_DAYS`` gives way to the next one.
    """
    earliest = today + timedelta(days=MIN_PLAN_DAYS)
    recurring = sorted(
        (day, label) for day, label in recurring_income if day >= earliest
    )
    if recurring:
        day, label = recurring[0]
        return NextIncome(date=day, source="recurring", label=label)
    if payroll_day is not None and 1 <= payroll_day <= 31:
        day = next(d for d in _payroll_dates(today, payroll_day) if d >= earliest)
        return NextIncome(date=day, source="payroll_day")
    return NextIncome(date=None, source="none")


def _pillar_floors(
    capacity: dict[str, EnvelopeCapacity], duration_days: int
) -> dict[str, Decimal]:
    """Convert monthly envelope limits into daily floors per pillar.

    A pillar whose categories carry limits is funded: the engine may not cut it
    below those limits, so it may never be zeroed. Without a configured parent
    there is no implicit cap derived from the category limits themselves.
    """
    floors: dict[str, Decimal] = {}
    for pillar, entry in capacity.items():
        if entry.funded:
            floors[pillar] = quantize_money(entry.category_limit_total / duration_days)
        else:
            floors[pillar] = Decimal("0")
    return floors


def _group_floors(
    current: dict[str, Decimal], floors: dict[str, Decimal]
) -> dict[str, Decimal]:
    """Spread a pillar floor over its groups proportionally to current shares."""
    group_floors: dict[str, Decimal] = {}
    pillars: dict[str, list[str]] = {}
    for group_key in current:
        pillars.setdefault(GROUP_PILLARS[group_key], []).append(group_key)
    for pillar, members in pillars.items():
        floor = floors.get(pillar, Decimal("0"))
        member_total = sum((current[key] for key in members), Decimal("0"))
        if floor <= 0 or member_total <= 0:
            for key in members:
                group_floors[key] = Decimal("0")
            continue
        allocated = Decimal("0")
        for key in members[:-1]:
            share = quantize_money(floor * current[key] / member_total)
            group_floors[key] = share
            allocated += share
        group_floors[members[-1]] = quantize_money(floor - allocated)
    return group_floors


def allocation_must_shrink(
    available: Decimal, daily_allocation: Decimal, remaining_days: int
) -> bool:
    """Whether A = R - P cannot carry today's daily allocation for n days.

    The simulation and the proposal both decide a cut with this rule, on the
    unrounded A; rounding only shapes the amounts shown and written.
    """
    return available < daily_allocation * remaining_days


def propose_rebalance(
    *,
    totals: PlanTotals,
    duration_days: int,
    current_day: int,
    purchase_amount: Decimal,
    remaining_budget: Decimal,
    capacity: dict[str, EnvelopeCapacity],
) -> RebalanceProposal:
    """Propose new daily group amounts after a confirmed purchase.

    `remaining_budget` is the money still available in the plan, so the new
    daily allowance spreads the rest of the plan over the remaining days. The
    engine reduces cuttable pillars in a fixed order and never drops a funded
    pillar below the sum of its existing category limits. When the purchase
    cannot be absorbed the proposal is infeasible and nothing is written.
    """
    if current_day < 1 or current_day > duration_days:
        raise ValueError("current_day must fall inside the plan")
    remaining_days = duration_days - current_day + 1
    current = {group.group_key: group.daily_amount for group in totals.groups}
    current_total = sum(current.values(), Decimal("0"))
    available = remaining_budget - purchase_amount
    if available < 0:
        raise RebalanceInfeasible("Purchase exceeds the remaining budget of the plan")
    if allocation_must_shrink(available, current_total, remaining_days):
        # A cut the rule asks for removes at least a cent, even where A / n
        # rounds back up to today's allocation.
        target_daily = min(
            quantize_money(available / remaining_days), current_total - _CENTS
        )
    else:
        target_daily = current_total

    floors = _pillar_floors(capacity, duration_days)
    group_floors = _group_floors(current, floors)
    proposed = dict(current)

    cut = quantize_money(current_total - target_daily)
    if cut > 0:
        # Reduce the pillars in a fixed order: wants, then culture, then
        # unexpected, and only then needs. Within a pillar the groups shrink
        # proportionally so the split keeps its shape.
        for pillar in (*CUT_ORDER, "needs"):
            if cut <= 0:
                break
            members = [key for key in proposed if GROUP_PILLARS[key] == pillar]
            if not members:
                continue
            pillar_total = sum((proposed[key] for key in members), Decimal("0"))
            reducible = quantize_money(
                sum(
                    (proposed[key] - group_floors[key] for key in members),
                    Decimal("0"),
                )
            )
            if reducible <= 0:
                continue
            take = min(cut, reducible)
            removed = Decimal("0")
            for key in members[:-1]:
                share = quantize_money(take * proposed[key] / pillar_total)
                share = min(share, quantize_money(proposed[key] - group_floors[key]))
                proposed[key] = quantize_money(proposed[key] - share)
                removed += share
            last = members[-1]
            share = quantize_money(take - removed)
            share = min(share, quantize_money(proposed[last] - group_floors[last]))
            proposed[last] = quantize_money(proposed[last] - share)
            removed += share
            cut = quantize_money(cut - removed)
    if cut > 0:
        raise RebalanceInfeasible(
            "Purchase cannot be absorbed without breaking an envelope limit"
        )

    warnings: list[str] = []
    for pillar in CUT_ORDER:
        members = [key for key in proposed if GROUP_PILLARS[key] == pillar]
        if not members:
            continue
        pillar_total = sum((proposed[key] for key in members), Decimal("0"))
        if pillar_total <= 0 and floors.get(pillar, Decimal("0")) > 0:
            raise RebalanceInfeasible(
                f"Pillar {pillar} still carries category limits and cannot be zeroed"
            )
        if pillar_total <= 0:
            warnings.append(f"{pillar} đã bị cắt về 0 để hấp thụ khoản mua")
    for pillar, floor in floors.items():
        if floor <= 0:
            continue
        members = [key for key in proposed if GROUP_PILLARS[key] == pillar]
        pillar_total = sum((proposed[key] for key in members), Decimal("0"))
        if pillar_total + Decimal("0.01") < floor:
            raise RebalanceInfeasible(
                f"Pillar {pillar} would fall below its category limits"
            )

    allocations = tuple(
        PlanAllocation(
            group_key=group.group_key,
            pillar=group.pillar,
            daily_amount=proposed[group.group_key],
        )
        for group in totals.groups
    )
    daily_after = quantize_money(sum(proposed.values(), Decimal("0")))
    return RebalanceProposal(
        allocations=allocations,
        daily_allowance_before=quantize_money(current_total),
        daily_allowance_after=daily_after,
        remaining_days=remaining_days,
        unallocated_amount=quantize_money(available - daily_after * remaining_days),
        warnings=tuple(warnings),
    )


def is_expensive_purchase(amount: Decimal, plan: BudgetPlan) -> bool:
    """Apply the large purchase policy; a price on a threshold is large."""
    return (
        amount >= LARGE_PURCHASE_BUDGET_SHARE * plan.spendable_budget
        or amount >= LARGE_PURCHASE_DAILY_MULTIPLE * plan.daily_allowance
    )


def evaluate_purchase_impact(
    *,
    plan: BudgetPlan,
    current_day: int,
    amount: Decimal,
    remaining_balance: Decimal | None,
) -> PurchaseImpactResult:
    """Classify a proposed purchase against the plan and the survival floor."""
    remaining_days = plan.duration_days - current_day + 1
    if remaining_days < 1:
        raise ValueError("current_day must fall inside the plan")
    is_expensive = is_expensive_purchase(amount, plan)
    if remaining_balance is None:
        return PurchaseImpactResult(
            level="INSUFFICIENT_DATA",
            plan_id=plan.id,
            daily_allowance_now=plan.daily_allowance,
            daily_allowance_after=None,
            survival_floor=plan.survival_floor,
            remaining_days=remaining_days,
            reason=(
                "Chưa đủ lịch sử số dư để dự báo, chưa thể kết luận khoản mua này."
            ),
            is_expensive=is_expensive,
        )
    # A = R - P is compared with n x threshold, so a cent lost to rounding
    # never moves a verdict; only the capacity shown is rounded.
    available = remaining_balance - amount
    daily_after = quantize_money(available / remaining_days)
    below_floor = available < plan.survival_floor * remaining_days
    if below_floor:
        # Falling below the survival floor is the strongest signal, so it is
        # checked before the plain "still within the daily allowance" case.
        level: ImpactLevel = "CRITICAL_DANGER"
        reason = "Khoản mua khiến hạn mức ngày thấp hơn sàn sống tối thiểu."
    elif available <= plan.daily_allowance * remaining_days:
        level = "SAFE"
        reason = "Khoản mua vẫn nằm trong hạn mức ngày của kế hoạch."
    else:
        level = "WARNING_REBALANCE_NEEDED"
        reason = "Khoản mua làm kế hoạch chặt hơn, nên cân nhắc điều chỉnh."
    allocated = sum((group.daily_amount for group in plan.groups), Decimal("0"))
    return PurchaseImpactResult(
        level=level,
        plan_id=plan.id,
        daily_allowance_now=plan.daily_allowance,
        daily_allowance_after=daily_after,
        survival_floor=plan.survival_floor,
        remaining_days=remaining_days,
        reason=reason,
        is_expensive=is_expensive,
        remaining_balance=remaining_balance,
        daily_capacity=daily_after,
        risk_level="BELOW_FLOOR" if below_floor else "NORMAL",
        needs_rebalance=allocation_must_shrink(available, allocated, remaining_days),
    )
