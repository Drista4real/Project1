"""Application services for the deterministic budget engine.

These services orchestrate the domain calculations and the persistence port.
They never compute money with a language model and never trust a client
supplied user id.
"""

from collections.abc import Callable
from datetime import date, timedelta
from decimal import Decimal

from pydantic import ValidationError

from app.domain.budget_plan import (
    BudgetPlan,
    BudgetPlanCreateInput,
    BudgetPlanRepository,
    DailyAllocation,
    PlanSpendingSource,
    PlanTotals,
    PurchaseImpactRequest,
    PurchaseImpactResult,
    RebalanceRequest,
    RebalanceResult,
    RemainingBalanceSource,
    SetupDefaults,
    SetupDefaultsSource,
    SetupFixedExpense,
    build_daily_allocations,
    compute_plan_totals,
    evaluate_purchase_impact,
    local_today,
    next_income_date,
    plan_day,
    propose_rebalance,
    select_current_plan,
    spending_by_day_and_group,
    with_recorded_spending,
)
from app.domain.transactions import TransactionError

#: Why the monthly setup cannot make a plan from the user's answers.
PLAN_NOT_FUNDED_MESSAGE = (
    "Số tiền hiện có phải nhiều hơn chi cố định và tiền để dành."
)

#: How far ahead fixed costs are read when no income date is known.
DEFAULT_SETUP_DAYS = 30

#: Why a plan cannot be simulated or rebalanced when it is not current.
NO_CURRENT_PLAN_MESSAGE = "Chưa có kế hoạch hiện hành."
NOT_CURRENT_PLAN_MESSAGE = "Kế hoạch này không phải kế hoạch hiện hành."

#: How many open plans are read per page while choosing the current plan.
_OPEN_PLAN_PAGE = 100

#: Why no rebalance is proposed when the plan's spending is unknown.
INSUFFICIENT_DATA_MESSAGE = "Chưa đủ dữ liệu chi tiêu để đề xuất điều chỉnh."


class InsufficientPlanData(TransactionError):
    """The remaining balance of the plan is unknown, so nothing is proposed.

    ``code`` is the ``INSUFFICIENT_DATA`` impact level; the tool registry
    reports it as the outcome's error code.
    """

    code = "INSUFFICIENT_DATA"


def find_current_plan(
    repository: BudgetPlanRepository, today: date
) -> BudgetPlan | None:
    """Expire the owner's overdue plans, then choose the current one.

    Every page of open plans is read: the list is ordered by id, so the plan
    with the latest start date can sit on any page.
    """
    plans: list[BudgetPlan] = []
    while True:
        page = repository.list_plans(True, _OPEN_PLAN_PAGE, len(plans), today)
        plans.extend(page["items"])
        if not page["items"] or len(plans) >= page["total"]:
            return select_current_plan(plans, today)


def require_current_plan(
    repository: BudgetPlanRepository, plan_id: int, today: date
) -> None:
    """Refuse with 409 a plan id that is not the owner's current plan."""
    current = find_current_plan(repository, today)
    if current is None:
        raise TransactionError(409, NO_CURRENT_PLAN_MESSAGE)
    if current.id != plan_id:
        raise TransactionError(409, NOT_CURRENT_PLAN_MESSAGE)


def plan_totals(plan: BudgetPlan) -> PlanTotals:
    """Rebuild the deterministic totals of a stored plan.

    The stored daily amounts are the source of truth; the ratios are only
    recovered to rebuild the group split for a proposal.
    """
    from app.domain.budget_plan import GROUP_PILLARS, PLAN_GROUPS

    groups = tuple(
        plan.groups[0].__class__(
            group_key=group.group_key,
            pillar=GROUP_PILLARS[group.group_key],
            daily_amount=group.daily_amount,
            total_amount=group.daily_amount * plan.duration_days,
        )
        for group in plan.groups
        if group.group_key in PLAN_GROUPS
    )
    return PlanTotals(
        spendable_budget=plan.spendable_budget,
        daily_allowance=plan.daily_allowance,
        survival_floor=plan.survival_floor,
        groups=groups,
    )


class BudgetPlanService:
    """Create, read and rebalance budget plans."""

    def __init__(
        self,
        repository: BudgetPlanRepository,
        balance_source: RemainingBalanceSource | None = None,
        spending_source: PlanSpendingSource | None = None,
        today: Callable[[], date] = local_today,
    ) -> None:
        self.repository = repository
        self.balance_source = balance_source
        self.spending_source = spending_source
        self.today = today

    def create(self, data: BudgetPlanCreateInput) -> BudgetPlan:
        """Build the allocation from validated inputs and persist it."""
        try:
            totals = compute_plan_totals(
                total_income=data.total_income,
                fixed_expenses=data.fixed_expenses,
                savings_target=data.savings_target,
                duration_days=data.duration_days,
                group_ratios=data.group_ratios,
                survival_floor_override=data.survival_floor_override,
            )
        except ValueError as error:
            raise TransactionError(422, str(error)) from error
        allocations = build_daily_allocations(
            totals=totals,
            duration_days=data.duration_days,
            start_date=data.start_date,
        )
        plan = BudgetPlan(
            id=0,
            title=data.title,
            status="ACTIVE",
            total_income=data.total_income,
            duration_days=data.duration_days,
            savings_target=data.savings_target,
            fixed_expenses=data.fixed_expenses,
            start_date=data.start_date,
            spendable_budget=totals.spendable_budget,
            daily_allowance=totals.daily_allowance,
            survival_floor=totals.survival_floor,
            plan_version=1,
            config_version="budget-engine-v1",
            groups=totals.groups,
            idempotency_key=data.idempotency_key,
        )
        return self.repository.create(plan, allocations)

    def preview(self, data: BudgetPlanCreateInput) -> PlanTotals:
        """Run the engine on the setup answers without saving a plan."""
        try:
            return compute_plan_totals(
                total_income=data.total_income,
                fixed_expenses=data.fixed_expenses,
                savings_target=data.savings_target,
                duration_days=data.duration_days,
                group_ratios=data.group_ratios,
                survival_floor_override=data.survival_floor_override,
            )
        except ValueError as error:
            raise TransactionError(422, PLAN_NOT_FUNDED_MESSAGE) from error

    def get(self, plan_id: int) -> BudgetPlan:
        """Return one plan owned by the authenticated user."""
        return self.repository.get(plan_id)

    def list_plans(self, active_only: bool, limit: int, offset: int) -> dict:
        """List plans owned by the authenticated user."""
        return self.repository.list_plans(active_only, limit, offset, self.today())

    def current_plan(self) -> BudgetPlan | None:
        """Return the owner's current plan after expiring the overdue ones."""
        return find_current_plan(self.repository, self.today())

    def allocations(self, plan_id: int) -> list[DailyAllocation]:
        """Return the daily projection of a plan with its recorded spending.

        The spending of each day is read from the ledger expenses, so an
        expense recorded anywhere in the app is taken off the plan.
        """
        plan = self.repository.get(plan_id)
        rows = self.repository.allocations(plan_id)
        if self.spending_source is None:
            return rows
        # A day of margin on each side covers the shift to the local day.
        start = plan.start_date - timedelta(days=1)
        end = plan.start_date + timedelta(days=plan.duration_days + 1)
        expenses = self.spending_source.expenses_between(start, end)
        return with_recorded_spending(rows, spending_by_day_and_group(expenses))

    def events(self, plan_id: int):
        """Return the audit trail of a plan."""
        self.repository.get(plan_id)
        return self.repository.events(plan_id)

    def propose(self, plan_id: int, current_day: int, purchase_amount: Decimal):
        """Return the deterministic rebalance proposal for a purchase.

        Only the current plan is rebalanced, so a plan id the chat model
        picked is refused unless it is the current one. The remaining budget
        is R from the balance source the simulation reads; when R is unknown
        the answer is ``INSUFFICIENT_DATA``, never an estimate.
        """
        today = self.today()
        require_current_plan(self.repository, plan_id, today)
        plan = self.repository.get(plan_id)
        # The client's day is kept in the contract but never trusted.
        current_day = plan_day(plan, today)
        if not 1 <= current_day <= plan.duration_days:
            raise InsufficientPlanData(422, INSUFFICIENT_DATA_MESSAGE)
        # Today's allocation, never another day's; without it data is missing.
        plan = plan.model_copy(
            update={"groups": self.repository.groups_on(plan.id, today)}
        )
        if not plan.groups:
            raise InsufficientPlanData(422, INSUFFICIENT_DATA_MESSAGE)
        remaining = None
        if self.balance_source is not None:
            remaining = self.balance_source.remaining_balance(plan, current_day)
        if remaining is None:
            raise InsufficientPlanData(422, INSUFFICIENT_DATA_MESSAGE)
        capacity = self.repository.envelope_capacity(plan.start_date)
        totals = plan_totals(plan)
        try:
            return propose_rebalance(
                totals=totals,
                duration_days=plan.duration_days,
                current_day=current_day,
                purchase_amount=purchase_amount,
                remaining_budget=remaining,
                capacity=capacity,
            )
        except ValueError as error:
            raise TransactionError(422, str(error)) from error


class SetupDefaultsService:
    """Prefill the monthly setup from the owner's wallets, schedule and profile."""

    def __init__(self, source: SetupDefaultsSource) -> None:
        self.source = source

    def load(self, today: date) -> SetupDefaults:
        """Read what the setup can prefill for a plan that starts ``today``."""
        profile = self.source.profile() or {}
        income = next_income_date(
            today,
            [
                (
                    date.fromisoformat(str(row["next_execution_date"])),
                    row["description"],
                )
                for row in self.source.recurring_income(today)
            ],
            profile.get("payroll_day"),
        )
        end = income.date or today + timedelta(days=DEFAULT_SETUP_DAYS)
        expenses = sorted(
            (
                SetupFixedExpense(
                    description=row["description"],
                    amount=Decimal(str(row["amount"])),
                    next_date=row.get("next_execution_date"),
                )
                for row in self.source.recurring_expenses(today, end)
            ),
            key=lambda item: (item.next_date or end, item.description),
        )
        return SetupDefaults(
            available_balance=Decimal(self.source.available_balance()),
            next_income_date=income.date,
            next_income_source=income.source,
            next_income_label=income.label,
            fixed_expenses=expenses,
            monthly_savings_target=Decimal(
                str(profile.get("monthly_savings_target") or 0)
            ),
            has_plans=self.source.has_plans(),
        )


class PurchaseImpactService:
    """Answer whether a proposed purchase still fits the plan."""

    def __init__(
        self,
        repository: BudgetPlanRepository,
        balance_source: RemainingBalanceSource | None = None,
        today: Callable[[], date] = local_today,
    ) -> None:
        self.repository = repository
        self.balance_source = balance_source
        self.today = today

    def simulate(self, request: PurchaseImpactRequest) -> PurchaseImpactResult:
        """Classify the purchase; never guess when history is missing.

        Only the current plan is simulated, so the same spending is never
        read against several overlapping plans.
        """
        today = self.today()
        require_current_plan(self.repository, request.plan_id, today)
        plan = self.repository.get(request.plan_id)
        # The client's day is kept in the contract but never trusted.
        current_day = plan_day(plan, today)
        if not 1 <= current_day <= plan.duration_days:
            raise InsufficientPlanData(422, INSUFFICIENT_DATA_MESSAGE)
        # Today's allocation, never another day's.
        plan = plan.model_copy(
            update={"groups": self.repository.groups_on(plan.id, today)}
        )
        remaining_balance = None
        # Without today's allocation the impact is INSUFFICIENT_DATA.
        if self.balance_source is not None and plan.groups:
            remaining_balance = self.balance_source.remaining_balance(plan, current_day)
        try:
            return evaluate_purchase_impact(
                plan=plan,
                current_day=current_day,
                amount=request.amount,
                remaining_balance=remaining_balance,
            )
        except ValueError as error:
            raise TransactionError(422, str(error)) from error


def validate_rebalance_payload(payload: dict) -> RebalanceRequest:
    """Validate a rebalance payload before any write happens."""
    try:
        return RebalanceRequest.model_validate(payload)
    except ValidationError as error:
        raise TransactionError(422, "Invalid rebalance payload") from error


def rebalance(
    repository: BudgetPlanRepository, request: RebalanceRequest
) -> RebalanceResult:
    """Execute a confirmed rebalance through the single-transaction port."""
    try:
        return repository.rebalance(request)
    except TransactionError:
        raise
    except ValueError as error:
        raise TransactionError(422, str(error)) from error
