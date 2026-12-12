"""Validated plan inputs, allocations and envelope capacity."""

from datetime import date
from decimal import ROUND_HALF_UP, Decimal
from typing import Literal
from uuid import UUID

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

MONEY_QUANTUM = Decimal("0.01")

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
    return value.quantize(MONEY_QUANTUM, rounding=ROUND_HALF_UP)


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
