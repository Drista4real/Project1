"""Purchase simulation, proposed cuts and persisted choices (ADRs 0013 and 0015)."""

from datetime import date, datetime
from decimal import Decimal
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

from app.domain.budget_models import (
    MONEY_QUANTUM,
    BudgetPlan,
    EnvelopeCapacity,
    GroupKey,
    Pillar,
    PlanAllocation,
    PlanTotals,
    quantize_money,
)
from app.domain.envelope_floors import (
    daily_group_floors,
    daily_pillar_floors,
    groups_by_pillar,
)

ImpactLevel = Literal[
    "SAFE",
    "WARNING_REBALANCE_NEEDED",
    "CRITICAL_DANGER",
    "INSUFFICIENT_DATA",
]

#: Where the capacity after a purchase stands against the survival floor.
RiskLevel = Literal["NORMAL", "BELOW_FLOOR"]

#: The large purchase policy: P >= 10% x B_spendable or P >= 3 x D_current.
LARGE_PURCHASE_POLICY = "large-purchase-v1"
LARGE_PURCHASE_BUDGET_SHARE = Decimal("0.10")
LARGE_PURCHASE_DAILY_MULTIPLE = 3

#: Pillars the engine may reduce, in the order the engine reduces them.
CUT_ORDER: tuple[Pillar, ...] = ("wants", "culture", "unexpected")


class RebalanceInfeasible(ValueError):
    """Raised when no valid allocation can absorb the requested purchase."""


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
            quantize_money(available / remaining_days), current_total - MONEY_QUANTUM
        )
    else:
        target_daily = current_total

    floors = daily_pillar_floors(capacity, duration_days)
    group_floors = daily_group_floors(current, floors)
    proposed = dict(current)
    members_by_pillar = groups_by_pillar(current)

    cut = quantize_money(current_total - target_daily)
    if cut > 0:
        # Reduce the pillars in a fixed order: wants, then culture, then
        # unexpected, and only then needs. Within a pillar the groups shrink
        # proportionally so the split keeps its shape.
        for pillar in (*CUT_ORDER, "needs"):
            if cut <= 0:
                break
            members = members_by_pillar.get(pillar, [])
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
        members = members_by_pillar.get(pillar, [])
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
        members = members_by_pillar.get(pillar, [])
        pillar_total = sum((proposed[key] for key in members), Decimal("0"))
        if pillar_total + MONEY_QUANTUM < floor:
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
