"""The deterministic goal plan engine (ADR 0018).

A goal plan is a new plan from tomorrow to the current plan's last day,
funded by what the current plan has left (``carry``) and setting aside the
goal's ``savings_target``. This module only computes: it reads nothing and
writes nothing. ``public.goal_plan_allocation`` computes the same result in
the database (``202612100001_goal_plan_allocation.sql``); both are checked
against ``backend/tests/fixtures/goal_plan_cases.json``, so a change here
must be made there too.

Rules beyond ADR 0018's text, decided with the engine:

- The envelope floors are ``daily_pillar_floors(capacity, n)``, as a purchase
  rebalance of the goal plan reads them. A plan shorter than a month gets a
  strict floor: the daily floor times ``n`` is close to the whole monthly
  limit, as it already is for any short plan.
- A group whose baseline is below its floor is first raised to the floor;
  no level leaves a group below its envelope floor. A funded pillar with no
  allocation today has no share to spread its floor by: its first group
  (food for needs) holds the whole floor.
- A cut that leaves a group so small that the last day of
  ``create_budget_plan``'s rounding would be negative is ``INFEASIBLE``
  (``TOO_SMALL_TO_SPLIT``), and so is a last day whose pillar falls under
  its daily floor (``BELOW_CATEGORY_LIMITS``): the rounding is not changed.
- A goal that cannot be planned at all is not ``INFEASIBLE``: it carries a
  ``not_applicable_reason`` and no money figures.
"""

from datetime import date, timedelta
from decimal import Decimal, localcontext
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, computed_field, model_validator

from app.domain.budget_plan import (
    GROUP_PILLARS,
    PLAN_GROUPS,
    EnvelopeCapacity,
    GroupKey,
    Pillar,
    daily_survival_floor,
    quantize_money,
)
from app.domain.envelope_floors import (
    daily_group_floors,
    daily_pillar_floors,
    groups_by_pillar,
)

#: The rules a goal plan result was computed with; stored on its proposal.
GOAL_PLAN_ALGORITHM_VERSION = "goal-plan-v1"

_ZERO = Decimal("0")
_CENTS = Decimal("100")
#: The pillars that hold a plan group; culture and unexpected limits never bind.
_PLAN_PILLARS = groups_by_pillar(PLAN_GROUPS)

NotApplicableReason = Literal[
    # The current plan ends today: a plan from tomorrow would have no day.
    "NO_DAYS_LEFT",
    # The target date is today or earlier.
    "DEADLINE_NOT_AFTER_TODAY",
    # target_amount − current_amount − saved_amount ≤ 0.
    "GOAL_REACHED",
]
InfeasibleReason = Literal[
    # spendable_new = carry − savings_target ≤ 0.
    "NO_SPENDABLE_MONEY",
    # The groups at their envelope floors already exceed spendable_new, or
    # the last day of a pillar falls under its daily floor.
    "BELOW_CATEGORY_LIMITS",
    # A group total too small to split over n days: its last day would be < 0.
    "TOO_SMALL_TO_SPLIT",
]
CutLevel = Literal["FITS", "CUT_WANTS", "CUT_NEEDS"]
GoalPlanLevel = Literal["FITS", "CUT_WANTS", "CUT_NEEDS", "BELOW_FLOOR", "INFEASIBLE"]

#: What the assistant tells the user for each reason.
REASON_MESSAGES: dict[str, str] = {
    "NO_DAYS_LEFT": (
        "Kế hoạch hiện tại kết thúc hôm nay, không còn ngày nào để lập "
        "kế hoạch mục tiêu."
    ),
    "DEADLINE_NOT_AFTER_TODAY": "Hạn của mục tiêu phải từ ngày mai trở đi.",
    "GOAL_REACHED": "Mục tiêu đã đủ tiền, không cần để dành thêm.",
    "NO_SPENDABLE_MONEY": "Số tiền còn lại không đủ cho khoản cần để dành.",
    "BELOW_CATEGORY_LIMITS": ("Không thể để dành số này mà vẫn giữ hạn mức danh mục."),
    "TOO_SMALL_TO_SPLIT": "Số tiền quá nhỏ để chia cho số ngày của kế hoạch.",
}


def _money(**bounds):
    return Field(max_digits=15, decimal_places=2, **bounds)


class GoalPlanInputs(BaseModel):
    """What the engine needs, read on the proposal's Vietnam day."""

    model_config = ConfigDict(extra="forbid")

    #: Today in Vietnam; the goal plan starts tomorrow.
    today: date
    #: The current plan's last day: ``start_date + duration_days − 1``.
    current_plan_last_day: date
    #: R = B_spendable − E of the current plan; may be negative.
    remaining_balance: Decimal = _money()
    #: The current plan's ``daily_allocations.amount`` on today's date.
    today_allocation: dict[GroupKey, Decimal]
    #: Expenses dated today, less those marked as this plan's fixed expenses.
    today_spent: Decimal = _money(ge=0)
    fixed_expenses: Decimal = _money(ge=0)
    #: Expenses marked against the current plan (``fixed_expense_plan_id``).
    marked_fixed: Decimal = _money(ge=0)
    target_amount: Decimal = _money(gt=0)
    current_amount: Decimal = _money(ge=0)
    #: X of "đã để dành X", added to ``current_amount`` before G; else 0.
    saved_amount: Decimal = _money(default=_ZERO, ge=0)
    target_date: date
    #: Category limits per pillar for the month of tomorrow (ADR 0005).
    category_limits: dict[Pillar, Decimal] = Field(default_factory=dict)

    @model_validator(mode="after")
    def validate_amounts(self):
        if set(self.today_allocation) != set(PLAN_GROUPS):
            raise ValueError("today_allocation needs food, transport and lifestyle")
        for amount in (*self.today_allocation.values(), *self.category_limits.values()):
            if amount < 0 or amount != quantize_money(amount):
                raise ValueError("amounts must be cents and not negative")
        return self


class GoalPlanGroup(BaseModel):
    """One planning group of the goal plan."""

    model_config = ConfigDict(extra="forbid")

    group_key: GroupKey
    pillar: Pillar
    #: Today's daily amount of the group in the current plan.
    daily_before: Decimal
    total_amount: Decimal
    #: The amount of days 1 to n − 1; the last day takes the remainder.
    daily_amount: Decimal
    last_day_amount: Decimal


class GoalPlanReview(BaseModel):
    """The goal plan the engine proposes, or why there is none."""

    model_config = ConfigDict(extra="forbid")

    algorithm_version: str = GOAL_PLAN_ALGORITHM_VERSION
    start_date: date
    duration_days: int
    days_to_target: int
    goal_remaining: Decimal
    not_applicable_reason: NotApplicableReason | None = None
    savings_target: Decimal | None = None
    carry: Decimal | None = None
    fixed_new: Decimal | None = None
    total_income: Decimal | None = None
    spendable_budget: Decimal | None = None
    survival_floor: Decimal | None = None
    infeasible_reason: InfeasibleReason | None = None
    cut_level: CutLevel | None = None
    below_floor: bool | None = None
    daily_allowance: Decimal | None = None
    groups: tuple[GoalPlanGroup, ...] = ()

    @computed_field
    @property
    def level(self) -> GoalPlanLevel | None:
        """``None`` when not applicable; the floor flag outranks the cut."""
        if self.not_applicable_reason is not None:
            return None
        if self.infeasible_reason is not None:
            return "INFEASIBLE"
        return "BELOW_FLOOR" if self.below_floor else self.cut_level


def _ceil_cents(numerator: Decimal, denominator: int) -> Decimal:
    """``numerator / denominator`` rounded up to the cent, in integers."""
    cents = int(numerator * _CENTS)
    return quantize_money(Decimal(-(-cents // denominator)) / _CENTS)


def _split(
    spendable: Decimal,
    baseline: dict[str, Decimal],
    floor: dict[str, Decimal],
) -> tuple[CutLevel, dict[str, Decimal]]:
    """Group totals over the plan that sum to ``spendable``; floors are kept.

    The caller has checked that the floors fit. Lifestyle (wants) is cut
    first, then food and transport (needs) in their baseline ratio.
    """
    raised = {key: max(baseline[key], floor[key]) for key in PLAN_GROUPS}
    shortfall = sum(raised.values(), _ZERO) - spendable
    if shortfall <= 0:
        return "FITS", {**raised, "lifestyle": raised["lifestyle"] - shortfall}
    if raised["lifestyle"] - shortfall >= floor["lifestyle"]:
        return "CUT_WANTS", {**raised, "lifestyle": raised["lifestyle"] - shortfall}
    needs = spendable - floor["lifestyle"]
    needs_baseline = baseline["food"] + baseline["transport"]
    if needs_baseline == 0:
        food = floor["food"]
    else:
        food = quantize_money(needs * baseline["food"] / needs_baseline)
    food = min(max(food, floor["food"]), needs - floor["transport"])
    return "CUT_NEEDS", {
        "food": food,
        "transport": needs - food,
        "lifestyle": floor["lifestyle"],
    }


def review_goal_plan(inputs: GoalPlanInputs) -> GoalPlanReview:
    """Compute the goal plan for ``inputs``; the same inputs, the same plan."""
    # Amounts reach 13 digits, so a product of two runs past Decimal's default
    # 28 significant digits. At 60 every product is exact and every quotient
    # is far finer than the cent both this engine and the database round at.
    with localcontext() as context:
        context.prec = 60
        return _review(inputs)


def _review(inputs: GoalPlanInputs) -> GoalPlanReview:
    start = inputs.today + timedelta(days=1)
    n = (inputs.current_plan_last_day - start).days + 1
    d = (inputs.target_date - start).days + 1
    g = inputs.target_amount - inputs.current_amount - inputs.saved_amount
    review = GoalPlanReview(
        start_date=start,
        duration_days=n,
        days_to_target=d,
        goal_remaining=quantize_money(g),
    )
    if n <= 0:
        return review.model_copy(update={"not_applicable_reason": "NO_DAYS_LEFT"})
    if d < 1:
        return review.model_copy(
            update={"not_applicable_reason": "DEADLINE_NOT_AFTER_TODAY"}
        )
    if g <= 0:
        return review.model_copy(update={"not_applicable_reason": "GOAL_REACHED"})

    # The deadline inside the plan sets the whole remainder aside; otherwise
    # the goal's even pace, rounded up so a chain of plans never ends short.
    savings = g if d <= n else _ceil_cents(g * n, d)
    today_total = sum((inputs.today_allocation[key] for key in PLAN_GROUPS), _ZERO)
    carry = inputs.remaining_balance - max(_ZERO, today_total - inputs.today_spent)
    fixed_new = max(_ZERO, inputs.fixed_expenses - inputs.marked_fixed)
    spendable = carry - savings
    # The floor create_budget_plan stores; the override is not carried over.
    survival_floor = daily_survival_floor(fixed_new, n)
    review = review.model_copy(
        update={
            # Every figure is exact in cents; quantizing only fixes the
            # exponent, so the JSON matches the database text digit for digit.
            "savings_target": quantize_money(savings),
            "carry": quantize_money(carry),
            "fixed_new": quantize_money(fixed_new),
            "total_income": quantize_money(carry + fixed_new),
            "spendable_budget": quantize_money(spendable),
            "survival_floor": survival_floor,
        }
    )
    if spendable <= 0:
        return review.model_copy(update={"infeasible_reason": "NO_SPENDABLE_MONEY"})

    capacity = {
        pillar: EnvelopeCapacity(pillar=pillar, category_limit_total=limit)
        for pillar, limit in inputs.category_limits.items()
    }
    current = {key: inputs.today_allocation[key] for key in PLAN_GROUPS}
    pillar_floor = daily_pillar_floors(capacity, n)
    group_floor = daily_group_floors(current, pillar_floor)
    for pillar, members in _PLAN_PILLARS.items():
        if pillar_floor.get(pillar, _ZERO) > 0 and not any(
            current[key] for key in members
        ):
            # No share today to spread the floor by; a funded pillar at 0 is
            # what propose_rebalance refuses.
            group_floor[members[0]] = pillar_floor[pillar]
    floor = {key: group_floor[key] * n for key in PLAN_GROUPS}
    if sum(floor.values(), _ZERO) > spendable:
        return review.model_copy(update={"infeasible_reason": "BELOW_CATEGORY_LIMITS"})

    baseline = {key: current[key] * n for key in PLAN_GROUPS}
    cut_level, totals = _split(spendable, baseline, floor)
    groups = []
    for key in PLAN_GROUPS:
        # create_budget_plan's rounding: the last day takes the remainder.
        daily = quantize_money(totals[key] / n)
        last = totals[key] - daily * (n - 1)
        if last < 0:
            return review.model_copy(update={"infeasible_reason": "TOO_SMALL_TO_SPLIT"})
        groups.append(
            GoalPlanGroup(
                group_key=key,
                pillar=GROUP_PILLARS[key],
                daily_before=quantize_money(current[key]),
                total_amount=quantize_money(totals[key]),
                daily_amount=daily,
                last_day_amount=quantize_money(last),
            )
        )
    for pillar in _PLAN_PILLARS:
        last_day = sum(
            (group.last_day_amount for group in groups if group.pillar == pillar),
            _ZERO,
        )
        # The last day takes the remainder, so it can fall under the floor the
        # earlier days keep.
        if last_day < pillar_floor.get(pillar, _ZERO):
            return review.model_copy(
                update={"infeasible_reason": "BELOW_CATEGORY_LIMITS"}
            )
    return review.model_copy(
        update={
            "cut_level": cut_level,
            # As the purchase verdict compares A on the first day: against the
            # stored daily floor times n. Equal is not below.
            "below_floor": spendable < survival_floor * n,
            "daily_allowance": quantize_money(spendable / n),
            "groups": tuple(groups),
        }
    )
