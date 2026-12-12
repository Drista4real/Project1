"""Propose a goal plan from the current plan's data (ADR 0018).

The service reads the engine's inputs, runs ``review_goal_plan`` and stores
the feasible result as a ``GOAL`` proposal. It writes no plan, allocation,
goal or event: ``confirm_goal_plan_proposal`` recomputes and applies it.
"""

from collections.abc import Callable
from dataclasses import dataclass, replace
from datetime import date, timedelta
from decimal import Decimal
from uuid import uuid4

from app.application.budget_plan import (
    INSUFFICIENT_DATA_MESSAGE,
    InsufficientPlanData,
    _sha256,
    open_plans,
    read_stably,
)
from app.domain.budget_plan import (
    OPTION_APPLY,
    OPTION_APPLY_BELOW_FLOOR,
    OPTION_CANCEL,
    BudgetPlan,
    BudgetPlanRepository,
    ProposalDraft,
    SpendingSnapshot,
    SpendingSnapshotSource,
    StoredProposal,
    local_today,
    plan_end_date,
    select_current_plan,
)
from app.domain.goal_plan import (
    GOAL_PLAN_ALGORITHM_VERSION,
    GoalPlanInputs,
    GoalPlanReview,
    review_goal_plan,
)
from app.domain.transactions import TransactionError

#: Why no goal plan is proposed: a goal plan spends what a current plan has left.
GOAL_NEEDS_A_PLAN_MESSAGE = (
    "Chưa có kế hoạch hiện hành, hãy lập kế hoạch chi tiêu trước khi đặt mục tiêu."
)
#: Such a plan would beat the goal plan when its day came (ADR 0018).
FUTURE_PLAN_MESSAGE = "Đã có kế hoạch bắt đầu sau hôm nay."
GOAL_UNAVAILABLE_MESSAGE = "Mục tiêu không khả dụng."
GOAL_NEEDS_A_DATE_MESSAGE = "Hãy cho biết hạn của mục tiêu, từ ngày mai trở đi."
GOAL_AMOUNT_DIFFERS_MESSAGE = (
    "Số tiền khác với mục tiêu đã lưu; hãy sửa mục tiêu trước rồi lập kế hoạch."
)
SAVED_NOT_THIS_GOAL_MESSAGE = (
    "Kế hoạch hiện tại không để dành cho mục tiêu này, nên không có khoản đã để dành."
)

#: The pillars that hold a plan group; the engine reads only their limits.
_PILLARS_WITH_GROUPS = ("needs", "wants")


@dataclass(frozen=True)
class ReviewedGoal:
    """The goal as the user reviews it; the proposal stores this copy."""

    goal_id: int | None
    name: str
    target_amount: Decimal
    current_amount: Decimal
    target_date: date
    #: X of "đã để dành X": the current plan's savings target, or None.
    saved_amount: Decimal | None


@dataclass(frozen=True)
class GoalPlanPreview:
    """One read of the inputs, the engine's review and the stored proposal."""

    #: The current plan, with today's groups.
    plan: BudgetPlan
    today: date
    goal: ReviewedGoal
    #: The name of the goal the current plan names, when it is another goal.
    replaced_goal_name: str | None
    remaining_balance: Decimal
    review: GoalPlanReview
    stored: StoredProposal | None = None

    @property
    def daily_allowance_before(self) -> Decimal:
        """Today's daily allowance of the current plan."""
        return sum((group.daily_amount for group in self.plan.groups), Decimal("0"))

    @property
    def floor_shortfall(self) -> Decimal | None:
        """How far below the survival floor over n days the plan is, or None.

        ``below_floor`` is ``spendable < survival_floor × n`` (ADR 0018), so
        this is what the user gives up below the floor, as in a purchase.
        """
        review = self.review
        if not review.below_floor:
            return None
        return review.survival_floor * review.duration_days - review.spendable_budget


class GoalPlanService:
    """Preview a goal plan and store the proposal the user may tap."""

    def __init__(
        self,
        repository: BudgetPlanRepository,
        spending_source: SpendingSnapshotSource | None = None,
        today: Callable[[], date] = local_today,
    ) -> None:
        self.repository = repository
        self.spending_source = spending_source
        self.today = today

    def create_proposal(
        self,
        *,
        source_revision: int,
        goal_id: int | None,
        name: str | None,
        target_amount: Decimal | None,
        target_date: date | None,
        saved_previous_target: bool = False,
    ) -> GoalPlanPreview:
        """Review a goal plan and store it when it can be applied.

        ``source_revision`` is read by the caller before any input, as in
        ``BudgetPlanService.create_proposal``. A review that is not
        applicable or ``INFEASIBLE`` stores nothing: it has no option to
        apply, and its reason is the answer.
        """
        preview, revision = read_stably(
            self.repository.finance_revision,
            lambda: self._review(
                goal_id, name, target_amount, target_date, saved_previous_target
            ),
            first=source_revision,
        )
        if preview.review.level in (None, "INFEASIBLE"):
            return preview
        return replace(preview, stored=self._store(preview, revision))

    def current_plan(self) -> BudgetPlan:
        """The plan a goal plan would replace (ADR 0018).

        Without a current plan there is nothing to spend from, and an open
        plan that starts after today would beat the goal plan: both are 409.
        The goal chips check it first, so a user without a plan is never
        asked to pick a goal.
        """
        today = self.today()
        plans = open_plans(self.repository)
        plan = select_current_plan(plans, today)
        if plan is None:
            raise TransactionError(409, GOAL_NEEDS_A_PLAN_MESSAGE)
        if any(other.start_date > today for other in plans):
            raise TransactionError(409, FUTURE_PLAN_MESSAGE)
        return plan

    def _review(
        self,
        goal_id: int | None,
        name: str | None,
        target_amount: Decimal | None,
        target_date: date | None,
        saved_previous_target: bool,
    ) -> GoalPlanPreview:
        """``create_proposal``'s review for one read of its inputs."""
        today = self.today()
        plan = self.current_plan()
        # Today's allocation, never another day's; without it data is missing.
        plan = plan.model_copy(
            update={"groups": self.repository.groups_on(plan.id, today)}
        )
        if not plan.groups:
            raise InsufficientPlanData(422, INSUFFICIENT_DATA_MESSAGE)
        goal = self._goal(
            plan, goal_id, name, target_amount, target_date, saved_previous_target
        )
        snapshot = (
            self.spending_source.spending_snapshot(plan)
            if self.spending_source is not None
            else None
        )
        if snapshot is None:
            raise InsufficientPlanData(422, INSUFFICIENT_DATA_MESSAGE)
        _require_source_inputs(plan, snapshot)
        capacity = self.repository.envelope_capacity(today + timedelta(days=1))
        try:
            review = review_goal_plan(
                GoalPlanInputs(
                    today=today,
                    current_plan_last_day=plan_end_date(
                        plan.start_date, plan.duration_days
                    ),
                    remaining_balance=snapshot.remaining_balance,
                    today_allocation={
                        group.group_key: group.daily_amount for group in plan.groups
                    },
                    today_spent=snapshot.today_spent,
                    fixed_expenses=plan.fixed_expenses,
                    marked_fixed=snapshot.marked_fixed,
                    target_amount=goal.target_amount,
                    current_amount=goal.current_amount,
                    saved_amount=goal.saved_amount or Decimal("0"),
                    target_date=goal.target_date,
                    # A pillar without a category limit binds nothing.
                    category_limits={
                        pillar: (
                            capacity[pillar].category_limit_total
                            if pillar in capacity
                            else Decimal("0")
                        )
                        for pillar in _PILLARS_WITH_GROUPS
                    },
                )
            )
        except ValueError as error:
            raise InsufficientPlanData(422, INSUFFICIENT_DATA_MESSAGE) from error
        _require_source_outputs(plan, review)
        replaced = (
            self.repository.goal(plan.goal_id)
            if plan.goal_id is not None and plan.goal_id != goal.goal_id
            else None
        )
        return GoalPlanPreview(
            plan=plan,
            today=today,
            goal=goal,
            replaced_goal_name=replaced["name"] if replaced else None,
            remaining_balance=snapshot.remaining_balance,
            review=review,
        )

    def _goal(
        self,
        plan: BudgetPlan,
        goal_id: int | None,
        name: str | None,
        target_amount: Decimal | None,
        target_date: date | None,
        saved_previous_target: bool,
    ) -> ReviewedGoal:
        """The goal the user reviews: a stored goal of theirs, or a new one.

        A stored goal's name, amounts and date are read, never taken from the
        model; a date is asked for only when the goal has none. X is read
        from the current plan, and only when that plan names this goal.
        """
        if goal_id is None:
            if saved_previous_target:
                raise TransactionError(422, SAVED_NOT_THIS_GOAL_MESSAGE)
            if target_date is None:
                raise TransactionError(422, GOAL_NEEDS_A_DATE_MESSAGE)
            if not name or target_amount is None:
                raise TransactionError(422, "Mục tiêu mới cần tên và số tiền.")
            return ReviewedGoal(
                goal_id=None,
                name=name,
                target_amount=target_amount,
                current_amount=Decimal("0"),
                target_date=target_date,
                saved_amount=None,
            )
        row = self.repository.goal(goal_id)
        if row is None:
            raise TransactionError(422, GOAL_UNAVAILABLE_MESSAGE)
        stored_amount = Decimal(str(row["target_amount"]))
        if target_amount is not None and target_amount != stored_amount:
            raise TransactionError(422, GOAL_AMOUNT_DIFFERS_MESSAGE)
        stored_date = (
            date.fromisoformat(str(row["target_date"]))
            if row.get("target_date")
            else None
        )
        if stored_date is not None and target_date not in (None, stored_date):
            raise TransactionError(
                422,
                f"Mục tiêu đã có hạn {stored_date:%d/%m/%Y}; hạn này không đổi được.",
            )
        deadline = stored_date or target_date
        if deadline is None:
            raise TransactionError(422, GOAL_NEEDS_A_DATE_MESSAGE)
        saved = None
        if saved_previous_target:
            if plan.goal_id != goal_id:
                raise TransactionError(422, SAVED_NOT_THIS_GOAL_MESSAGE)
            # A plan that set nothing aside saved nothing.
            saved = plan.savings_target if plan.savings_target > 0 else None
        return ReviewedGoal(
            goal_id=goal_id,
            name=str(row["name"]),
            target_amount=stored_amount,
            current_amount=Decimal(str(row["current_amount"])),
            target_date=deadline,
            saved_amount=saved,
        )

    def _store(self, preview: GoalPlanPreview, revision: int) -> StoredProposal:
        """Store the feasible review as a ``GOAL`` proposal."""
        goal = preview.goal
        fingerprint = _sha256(
            {
                "kind": "GOAL",
                "plan_id": preview.plan.id,
                "goal_id": goal.goal_id,
                "goal_name": goal.name,
                "goal_target_amount": str(goal.target_amount),
                "goal_current_amount": str(goal.current_amount),
                "goal_target_date": goal.target_date.isoformat(),
                "goal_saved_amount": (
                    str(goal.saved_amount) if goal.saved_amount is not None else None
                ),
                "local_date": preview.today.isoformat(),
            }
        )
        options = goal_plan_options(preview)
        draft = ProposalDraft(
            kind="GOAL",
            plan_id=preview.plan.id,
            plan_version=preview.plan.plan_version,
            source_revision=revision,
            local_date=preview.today,
            amount=preview.review.savings_target,
            options=options,
            # Detects a changed row; it proves nothing about who wrote it.
            digest=_sha256(
                {
                    "request_fingerprint": fingerprint,
                    "plan_version": preview.plan.plan_version,
                    "source_revision": revision,
                    "options": options,
                    "algorithm_version": GOAL_PLAN_ALGORITHM_VERSION,
                }
            ),
            algorithm_version=GOAL_PLAN_ALGORITHM_VERSION,
            floor_acknowledgement_required=bool(preview.review.below_floor),
            idempotency_key=uuid4(),
            request_fingerprint=fingerprint,
            goal_id=goal.goal_id,
            goal_name=goal.name,
            goal_target_amount=goal.target_amount,
            goal_current_amount=goal.current_amount,
            goal_target_date=goal.target_date,
            goal_saved_amount=goal.saved_amount,
        )
        return self.repository.create_proposal(draft)


def goal_plan_options(preview: GoalPlanPreview) -> list[dict]:
    """The choices stored with a goal plan proposal and shown as chips.

    The apply option holds the whole review and R, which the confirmation
    compares with what it recomputes (ADR 0018). Below the survival floor
    the apply choice has its own id, so a tap on it is the user's consent.
    """
    below = bool(preview.review.below_floor)
    return [
        {
            "option_id": OPTION_APPLY_BELOW_FLOOR if below else OPTION_APPLY,
            "action": "APPLY",
            "label": (
                "Áp dụng từ ngày mai dù dưới sàn sống"
                if below
                else "Áp dụng kế hoạch từ ngày mai"
            ),
            "floor_acknowledgement_required": below,
            "review": preview.review.model_dump(mode="json"),
            "remaining_balance": str(preview.remaining_balance),
        },
        {
            "option_id": OPTION_CANCEL,
            "action": "CANCEL",
            "label": "Hoãn lại, chưa áp dụng",
            "floor_acknowledgement_required": False,
        },
    ]


def _require_source_inputs(plan: BudgetPlan, snapshot: SpendingSnapshot) -> None:
    """Refuse inputs the running plan cannot have produced (ADR 0018).

    The engine trusts that R, M and today's spending come from ``plan``;
    R above the plan's spendable budget could give a plan whose figures its
    table cannot store.
    """
    if (
        snapshot.remaining_balance > plan.spendable_budget
        or snapshot.marked_fixed < 0
        or snapshot.today_spent < 0
    ):
        raise InsufficientPlanData(422, INSUFFICIENT_DATA_MESSAGE)


def _require_source_outputs(plan: BudgetPlan, review: GoalPlanReview) -> None:
    """The goal plan's fixed expenses and income stay within the source plan's."""
    if (review.fixed_new is not None and review.fixed_new > plan.fixed_expenses) or (
        review.total_income is not None and review.total_income > plan.total_income
    ):
        raise InsufficientPlanData(422, INSUFFICIENT_DATA_MESSAGE)
