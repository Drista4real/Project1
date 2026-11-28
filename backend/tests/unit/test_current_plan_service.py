"""The services and chat tools only act on the owner's current plan.

Overlapping open plans used to be read one by one, so the same expense was
taken off every plan, and the chat could pick any plan id. Now the
simulation and the chat rebalance refuse every plan but the current one.
"""

from datetime import date, timedelta
from decimal import Decimal
from unittest.mock import Mock
from uuid import uuid4

import pytest

import app.api.v1.chat_tools as chat_tools
from app.application.budget_plan import BudgetPlanService, PurchaseImpactService
from app.domain.budget_plan import (
    OPEN_PLAN_STATUSES,
    BudgetPlan,
    EnvelopeCapacity,
    PlanGroup,
    PurchaseImpactRequest,
    is_plan_expired,
    local_today,
)
from app.domain.chat import ToolCall
from app.domain.transactions import TransactionError

TODAY = date(2026, 11, 5)


def _plan(plan_id: int, start_date: date, **overrides) -> BudgetPlan:
    payload = {
        "id": plan_id,
        "title": "Kế hoạch",
        "status": "ACTIVE",
        "total_income": Decimal("8000000"),
        "duration_days": 7,
        "savings_target": Decimal("1000000"),
        "fixed_expenses": Decimal("1400000"),
        "start_date": start_date,
        "spendable_budget": Decimal("5600000"),
        "daily_allowance": Decimal("800000"),
        "survival_floor": Decimal("200000"),
        "plan_version": 1,
        "config_version": "budget-engine-v1",
        "groups": (
            PlanGroup(
                group_key="lifestyle",
                pillar="wants",
                daily_amount=Decimal("800000"),
                total_amount=Decimal("5600000"),
            ),
        ),
    }
    payload.update(overrides)
    return BudgetPlan(**payload)


class _Repository:
    """An in-memory store of one owner's plans that expires like the real one."""

    def __init__(self, plans: list[BudgetPlan]) -> None:
        self.plans = {plan.id: plan for plan in plans}
        self.rebalanced: list = []
        self.get_calls: list[int] = []

    def get(self, plan_id: int) -> BudgetPlan:
        self.get_calls.append(plan_id)
        if plan_id not in self.plans:
            raise TransactionError(404, "Budget plan not found")
        return self.plans[plan_id]

    def expire_overdue(self, today: date) -> int:
        overdue = [
            plan
            for plan in self.plans.values()
            if plan.status in OPEN_PLAN_STATUSES and is_plan_expired(plan, today)
        ]
        for plan in overdue:
            self.plans[plan.id] = plan.model_copy(update={"status": "EXPIRED"})
        return len(overdue)

    def list_plans(self, active_only, limit, offset, today=None) -> dict:
        if active_only:
            self.expire_overdue(today)
        items = [
            plan
            for plan in self.plans.values()
            if not active_only or plan.status in OPEN_PLAN_STATUSES
        ]
        items.sort(key=lambda plan: plan.id, reverse=True)
        return {
            "items": items[offset : offset + limit],
            "total": len(items),
            "limit": limit,
            "offset": offset,
        }

    def envelope_capacity(self, month: date) -> dict[str, EnvelopeCapacity]:
        return {
            pillar: EnvelopeCapacity(pillar=pillar)
            for pillar in ("needs", "wants", "culture", "unexpected")
        }

    def rebalance(self, request):
        self.rebalanced.append(request)
        raise AssertionError("a refused plan must never be rebalanced")


def _owner_plans(today: date = TODAY) -> list[BudgetPlan]:
    """Plan 3 is current; the others overlap, expired or have not started."""
    return [
        _plan(1, today - timedelta(days=35)),  # expired
        _plan(2, today - timedelta(days=4)),  # older overlapping plan
        _plan(3, today - timedelta(days=2)),  # current
        _plan(4, today + timedelta(days=5)),  # not started
    ]


def _impact(plan_id: int) -> PurchaseImpactRequest:
    return PurchaseImpactRequest(
        plan_id=plan_id, current_day=1, amount=Decimal("100000")
    )


class TestCurrentPlan:
    """The service applies the rule to the owner's plans."""

    def test_the_current_plan_follows_the_rule(self):
        repository = _Repository(_owner_plans())
        service = BudgetPlanService(repository, today=lambda: TODAY)

        assert service.current_plan().id == 3

    def test_overdue_plans_expire_before_the_choice(self):
        repository = _Repository(_owner_plans())
        BudgetPlanService(repository, today=lambda: TODAY).current_plan()

        assert repository.plans[1].status == "EXPIRED"
        assert repository.plans[2].status == "ACTIVE"

    def test_no_open_plan_means_no_current_plan(self):
        repository = _Repository([_plan(1, TODAY - timedelta(days=35))])
        service = BudgetPlanService(repository, today=lambda: TODAY)

        assert service.current_plan() is None

    def test_latest_start_date_wins_beyond_the_first_100_open_plans(self):
        older = [_plan(plan_id, TODAY - timedelta(days=2)) for plan_id in range(2, 102)]
        newest = _plan(1, TODAY)
        repository = _Repository([*older, newest])

        current = BudgetPlanService(repository, today=lambda: TODAY).current_plan()

        assert current is not None
        assert current.id == newest.id

    @pytest.mark.parametrize("plan_count", [100, 205])
    def test_page_boundary_and_later_page_tie_choose_larger_id(self, plan_count):
        older = [
            _plan(plan_id, TODAY - timedelta(days=2))
            for plan_id in range(3, plan_count + 1)
        ]
        repository = _Repository([*older, _plan(1, TODAY), _plan(2, TODAY)])

        current = BudgetPlanService(repository, today=lambda: TODAY).current_plan()

        assert current is not None
        assert current.id == 2


class TestSimulationUsesTheCurrentPlan:
    """A simulation on any plan but the current one is a conflict."""

    def _service(self, plans=None) -> PurchaseImpactService:
        repository = _Repository(_owner_plans() if plans is None else plans)
        return PurchaseImpactService(repository, today=lambda: TODAY)

    def test_the_current_plan_is_simulated(self):
        result = self._service().simulate(_impact(3))

        assert result.plan_id == 3

    @pytest.mark.parametrize(
        "plan_id",
        [
            pytest.param(1, id="expired"),
            pytest.param(2, id="older-overlap"),
            pytest.param(4, id="not-started"),
            pytest.param(99, id="other-owner"),
        ],
    )
    def test_any_other_plan_is_refused(self, plan_id):
        with pytest.raises(TransactionError) as caught:
            self._service().simulate(_impact(plan_id))

        assert caught.value.status == 409

    def test_without_a_current_plan_the_simulation_is_refused(self):
        with pytest.raises(TransactionError) as caught:
            self._service(plans=[]).simulate(_impact(1))

        assert caught.value.status == 409

    def test_foreign_and_nonexistent_plan_ids_have_the_same_conflict(self):
        repository = _Repository(_owner_plans())
        service = PurchaseImpactService(repository, today=lambda: TODAY)
        errors = []

        for plan_id in (99, 100):
            with pytest.raises(TransactionError) as caught:
                service.simulate(_impact(plan_id))
            errors.append((caught.value.status, str(caught.value)))

        assert errors[0] == errors[1]
        assert errors[0][0] == 409
        assert repository.get_calls == []


class TestRebalanceProposalUsesTheCurrentPlan:
    """The chat rebalance path proposes only for the current plan."""

    def test_the_current_plan_gets_a_proposal(self):
        service = BudgetPlanService(_Repository(_owner_plans()), today=lambda: TODAY)

        proposal = service.propose(3, 3, Decimal("100000"))

        assert proposal.remaining_days == 5

    def test_another_plan_is_refused(self):
        service = BudgetPlanService(_Repository(_owner_plans()), today=lambda: TODAY)

        with pytest.raises(TransactionError) as caught:
            service.propose(2, 3, Decimal("100000"))

        assert caught.value.status == 409


@pytest.fixture
def registry(monkeypatch):
    """A tool registry whose plan store is the in-memory owner store."""
    repository = _Repository(_owner_plans(local_today()))
    monkeypatch.setattr(
        chat_tools,
        "SupabaseBudgetPlanRepository",
        lambda client, user_id: repository,
    )
    tools = chat_tools.build_tool_registry(
        client=None, user_id="user-1", places=Mock()
    )
    return tools, repository


class TestChatToolsUseTheCurrentPlan:
    """A plan id from the language model is checked against the current plan."""

    @pytest.mark.asyncio
    async def test_the_simulation_tool_refuses_another_plan(self, registry):
        tools, _ = registry

        outcome = await tools.run(
            ToolCall(
                name="simulate_purchase_impact",
                arguments={
                    "plan_id": 2,
                    "current_day": 1,
                    "item_name": "Tai nghe",
                    "price": "100000",
                },
            )
        )

        assert not outcome.ok
        assert "hiện hành" in outcome.error

    @pytest.mark.asyncio
    async def test_the_rebalance_tool_refuses_an_expired_plan(self, registry):
        tools, repository = registry

        outcome = await tools.run(
            ToolCall(
                name="confirm_and_rebalance_budget",
                arguments={
                    "plan_id": 1,
                    "expected_version": 1,
                    "current_day": 1,
                    "purchase_amount": "100000",
                    "idempotency_key": str(uuid4()),
                },
            )
        )

        assert not outcome.ok
        assert "hiện hành" in outcome.error
        assert repository.plans[1].status == "EXPIRED"
        assert repository.rebalanced == []
