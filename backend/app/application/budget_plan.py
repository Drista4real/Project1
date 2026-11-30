"""Application services for the deterministic budget engine.

These services orchestrate the domain calculations and the persistence port.
They never compute money with a language model and never trust a client
supplied user id.
"""

import hashlib
import json
from collections.abc import Callable
from datetime import date, timedelta
from decimal import Decimal
from uuid import uuid4

from pydantic import ValidationError

from app.application.chat_tools import allocation_payload
from app.domain.budget_plan import (
    OPTION_APPLY,
    OPTION_APPLY_BELOW_FLOOR,
    OPTION_CANCEL,
    PROPOSAL_ALGORITHM_VERSION,
    BudgetPlan,
    BudgetPlanCreateInput,
    BudgetPlanRepository,
    DailyAllocation,
    GroupKey,
    PlanSpendingSource,
    PlanTotals,
    ProposalDraft,
    PurchaseImpactRequest,
    PurchaseImpactResult,
    RebalanceInfeasible,
    RebalanceProposal,
    RebalanceRequest,
    RebalanceResult,
    RebalanceReview,
    RemainingBalanceSource,
    SetupDefaults,
    SetupDefaultsSource,
    SetupFixedExpense,
    StoredProposal,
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

#: Why a reviewed purchase is INFEASIBLE.
NEGATIVE_AVAILABLE_MESSAGE = "Khoản mua vượt số tiền còn lại của kế hoạch."
ENVELOPE_LIMIT_MESSAGE = (
    "Không thể cắt hạn mức ngày mà vẫn giữ hạn mức các danh mục đã đặt."
)


#: Why nothing is computed when the plan's data kept changing while read.
UNSTABLE_DATA_MESSAGE = "Dữ liệu chi tiêu đang thay đổi, hãy thử lại sau giây lát."

#: Why a purchase is refused: the wallet is not the owner's or is archived.
WALLET_UNAVAILABLE_MESSAGE = "Ví không khả dụng, hãy chọn ví khác."


def require_usable_wallet(repository: BudgetPlanRepository, account_id: int) -> None:
    """Refuse a wallet that is not the owner's or is archived (ADR 0014)."""
    wallet = repository.wallet(account_id)
    if wallet is None or wallet.get("is_archived"):
        raise TransactionError(422, WALLET_UNAVAILABLE_MESSAGE)

#: Reads of one result's inputs before it is refused because writes kept
#: landing between them.
STABLE_READS = 3


class InsufficientPlanData(TransactionError):
    """The remaining balance of the plan is unknown, so nothing is proposed.

    ``code`` is the ``INSUFFICIENT_DATA`` impact level; the tool registry
    reports it as the outcome's error code.
    """

    code = "INSUFFICIENT_DATA"


def read_stably[T](
    revision: Callable[[], int],
    compute: Callable[[], T],
    first: int | None = None,
) -> tuple[T, int]:
    """Run ``compute`` between two reads of the finance revision (ADR 0013).

    ``compute`` reads every input of one result: the plan, today's groups,
    E and the envelope limits. When the revision moved in between, a write
    landed among those reads and they may mix two states, so all of them are
    read again; an error raised from such a mix is not trusted either. After
    ``STABLE_READS`` reads that each saw a write the answer is
    ``INSUFFICIENT_DATA``. ``first`` is a revision the caller already read
    before its first input. Returns the result and the revision it holds at.
    """
    before = revision() if first is None else first
    for attempt in range(STABLE_READS):
        if attempt:
            before = revision()
        error: TransactionError | None = None
        try:
            result = compute()
        except TransactionError as raised:
            error = raised
        if revision() == before:
            if error is not None:
                raise error
            return result, before
    raise InsufficientPlanData(422, UNSTABLE_DATA_MESSAGE)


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

        def compute() -> RebalanceProposal:
            plan, day, remaining = self._read_for_proposal(plan_id)
            try:
                return self._cut(plan, day, remaining, purchase_amount)
            except ValueError as error:
                raise TransactionError(422, str(error)) from error

        proposal, _ = read_stably(self.repository.finance_revision, compute)
        return proposal

    def review_rebalance(
        self, plan_id: int, purchase_amount: Decimal
    ) -> RebalanceReview:
        """The verdict and the cut for a purchase, from one read of R.

        Unlike ``propose``, an infeasible cut is an answer, not an error: the
        review says ``INFEASIBLE`` and why, so the user is told instead of
        refused. ``INSUFFICIENT_DATA`` is still raised.
        """
        review, _ = read_stably(
            self.repository.finance_revision,
            lambda: self._review(plan_id, purchase_amount),
        )
        return review

    def _review(self, plan_id: int, purchase_amount: Decimal) -> RebalanceReview:
        """``review_rebalance`` for one read of its inputs."""
        plan, current_day, remaining = self._read_for_proposal(plan_id)
        try:
            impact = evaluate_purchase_impact(
                plan=plan,
                current_day=current_day,
                amount=purchase_amount,
                remaining_balance=remaining,
            )
        except ValueError as error:
            raise TransactionError(422, str(error)) from error
        review = RebalanceReview(
            plan=plan,
            current_day=current_day,
            remaining_balance=remaining,
            purchase_amount=purchase_amount,
            impact=impact,
        )
        if review.available < 0:
            return review.model_copy(
                update={"infeasible_reason": NEGATIVE_AVAILABLE_MESSAGE}
            )
        try:
            proposal = self._cut(plan, current_day, remaining, purchase_amount)
        except RebalanceInfeasible:
            return review.model_copy(
                update={"infeasible_reason": ENVELOPE_LIMIT_MESSAGE}
            )
        return review.model_copy(update={"proposal": proposal})

    def create_proposal(
        self,
        plan_id: int,
        purchase_amount: Decimal,
        *,
        source_revision: int,
        group_key: GroupKey,
        description: str | None = None,
        account_id: int | None = None,
        category_id: int | None = None,
    ) -> tuple[RebalanceReview, StoredProposal | None]:
        """Review a purchase and store the feasible proposal.

        It writes no transaction, allocation or event. Choosing the current
        plan may mark an overdue plan ``EXPIRED``, as every path that chooses
        it does.

        ``source_revision`` is read by the caller before any input. The
        inputs are read again while it moves, and the database refuses the
        proposal when a write committed since raised it. An infeasible
        review stores nothing: there is no option to apply or cancel, and
        neither does a review without a wallet, which a purchase needs.
        """
        if account_id is not None:
            require_usable_wallet(self.repository, account_id)
        review, revision = read_stably(
            self.repository.finance_revision,
            lambda: self._review(plan_id, purchase_amount),
            first=source_revision,
        )
        if review.proposal is None or account_id is None:
            return review, None
        today = self.today()
        fingerprint = _sha256(
            {
                "kind": "PURCHASE",
                "plan_id": plan_id,
                "amount": str(purchase_amount),
                "group_key": group_key,
                "description": description,
                "account_id": account_id,
                "category_id": category_id,
                "local_date": today.isoformat(),
            }
        )
        options = proposal_options(review)
        draft = ProposalDraft(
            plan_id=plan_id,
            plan_version=review.plan.plan_version,
            source_revision=revision,
            local_date=today,
            amount=purchase_amount,
            options=options,
            # Detects a changed row; it proves nothing about who wrote it.
            digest=_sha256(
                {
                    "request_fingerprint": fingerprint,
                    "plan_version": review.plan.plan_version,
                    "source_revision": revision,
                    "options": options,
                    "algorithm_version": PROPOSAL_ALGORITHM_VERSION,
                }
            ),
            floor_acknowledgement_required=review.below_floor,
            idempotency_key=uuid4(),
            request_fingerprint=fingerprint,
            account_id=account_id,
            category_id=category_id,
            group_key=group_key,
            description=description,
        )
        return review, self.repository.create_proposal(draft)

    def _read_for_proposal(self, plan_id: int) -> tuple[BudgetPlan, int, Decimal]:
        """The current plan with today's groups, its day and R; E is read once."""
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
        return plan, current_day, remaining

    def _cut(
        self,
        plan: BudgetPlan,
        current_day: int,
        remaining: Decimal,
        purchase_amount: Decimal,
    ) -> RebalanceProposal:
        """Run the engine; raises ``RebalanceInfeasible`` when nothing fits."""
        return propose_rebalance(
            totals=plan_totals(plan),
            duration_days=plan.duration_days,
            current_day=current_day,
            purchase_amount=purchase_amount,
            remaining_budget=remaining,
            capacity=self.repository.envelope_capacity(plan.start_date),
        )


def _sha256(value: dict) -> str:
    """A digest of canonical JSON: sorted keys, no spaces, money as strings."""
    encoded = json.dumps(value, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(encoded.encode("utf-8")).hexdigest()


def proposal_options(review: RebalanceReview) -> list[dict]:
    """The choices stored with a feasible proposal and shown as chips.

    The shape is shared by PURCHASE and GOAL proposals. Below the survival
    floor the apply choice has its own id, so a tap on it is evidence that
    the user saw the floor warning.
    """
    proposal = review.proposal
    if proposal is None:
        raise ValueError("Only a feasible review has options")
    below = review.below_floor
    return [
        {
            "option_id": OPTION_APPLY_BELOW_FLOOR if below else OPTION_APPLY,
            "action": "APPLY",
            "label": (
                "Đã mua, ghi giao dịch và áp dụng dù dưới sàn sống"
                if below
                else "Đã mua, ghi giao dịch và áp dụng"
            ),
            "floor_acknowledgement_required": below,
            "allocations": allocation_payload(proposal.allocations),
            "daily_allowance_after": str(proposal.daily_allowance_after),
            "unallocated_amount": str(proposal.unallocated_amount),
        },
        {
            "option_id": OPTION_CANCEL,
            "action": "CANCEL",
            "label": "Hoãn lại, chưa áp dụng",
            "floor_acknowledgement_required": False,
            "allocations": [],
            "daily_allowance_after": None,
            "unallocated_amount": None,
        },
    ]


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
        read against several overlapping plans. The plan, today's groups and
        E are read between two reads of the finance revision, so a rebalance
        landing among them is read again instead of mixed in.
        """
        result, _ = read_stably(
            self.repository.finance_revision, lambda: self._simulate(request)
        )
        return result

    def _simulate(self, request: PurchaseImpactRequest) -> PurchaseImpactResult:
        """``simulate`` for one read of its inputs."""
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
