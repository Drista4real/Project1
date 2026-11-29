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
        service = BudgetPlanService(
            _Repository(_owner_plans()),
            balance_source=_Balance(Decimal("4000000")),
            today=lambda: TODAY,
        )

        proposal = service.propose(3, 3, Decimal("100000"))

        assert proposal.remaining_days == 5

    def test_another_plan_is_refused(self):
        service = BudgetPlanService(_Repository(_owner_plans()), today=lambda: TODAY)

        with pytest.raises(TransactionError) as caught:
            service.propose(2, 3, Decimal("100000"))

        assert caught.value.status == 409


class _Balance:
    """A remaining balance source that records which plan and day it read."""

    def __init__(self, remaining: Decimal | None) -> None:
        self.remaining = remaining
        self.calls: list[tuple[int, int]] = []

    def remaining_balance(self, plan: BudgetPlan, day_index: int) -> Decimal | None:
        self.calls.append((plan.id, day_index))
        return self.remaining


class TestProposalReadsTheRecordedBalance:
    """The proposal spreads R = B_spendable - E, not a share of the days.

    Plan 3 grants 5,600,000 over 7 days and today is its day 3, so n = 5.
    Spending on pace would leave 5,600,000 x 5 / 7 = 4,000,000.
    """

    @staticmethod
    def _propose(balance: _Balance, plan_id: int = 3, amount: str = "100000"):
        service = BudgetPlanService(
            _Repository(_owner_plans()), balance_source=balance, today=lambda: TODAY
        )
        return service.propose(plan_id, 3, Decimal(amount))

    def test_spending_less_than_the_pace_leaves_more_to_spread(self):
        # E = 1,000,000 so R = 4,600,000; A = 3,500,000 over 5 days.
        # The day ratio would give (4,000,000 - 1,100,000) / 5 = 580,000.
        proposal = self._propose(_Balance(Decimal("4600000")), amount="1100000")

        assert proposal.daily_allowance_after == Decimal("700000.00")

    def test_spending_more_than_the_pace_leaves_less_to_spread(self):
        # E = 2,000,000 so R = 3,600,000; A = 3,500,000 over 5 days.
        # The day ratio would give (4,000,000 - 100,000) / 5 = 780,000.
        proposal = self._propose(_Balance(Decimal("3600000")))

        assert proposal.daily_allowance_after == Decimal("700000.00")

    def test_simulation_and_proposal_read_the_same_balance(self):
        balance = _Balance(Decimal("3600000"))
        repository = _Repository(_owner_plans())
        simulated = PurchaseImpactService(
            repository, balance_source=balance, today=lambda: TODAY
        ).simulate(
            PurchaseImpactRequest(plan_id=3, current_day=3, amount=Decimal("100000"))
        )
        proposed = BudgetPlanService(
            repository, balance_source=balance, today=lambda: TODAY
        ).propose(3, 3, Decimal("100000"))

        assert balance.calls == [(3, 3), (3, 3)]
        assert simulated.daily_allowance_after == proposed.daily_allowance_after

    def test_an_unknown_balance_is_insufficient_data(self):
        with pytest.raises(TransactionError) as caught:
            self._propose(_Balance(None))

        assert caught.value.status == 422
        assert caught.value.code == "INSUFFICIENT_DATA"

    def test_without_a_balance_source_there_is_no_day_ratio_fallback(self):
        service = BudgetPlanService(_Repository(_owner_plans()), today=lambda: TODAY)

        with pytest.raises(TransactionError) as caught:
            service.propose(3, 3, Decimal("100000"))

        assert caught.value.code == "INSUFFICIENT_DATA"

    @pytest.mark.parametrize("current_day", [0, 8], ids=["before", "after"])
    def test_a_day_outside_the_plan_is_refused_before_the_balance(self, current_day):
        # Plan 3 lasts 7 days.
        balance = _Balance(Decimal("4000000"))
        service = BudgetPlanService(
            _Repository(_owner_plans()), balance_source=balance, today=lambda: TODAY
        )

        with pytest.raises(TransactionError) as caught:
            service.propose(3, current_day, Decimal("100000"))

        assert caught.value.status == 422
        assert caught.value.message == "Ngày không thuộc kế hoạch này."
        assert balance.calls == []

    def test_a_negative_remaining_balance_is_infeasible(self):
        with pytest.raises(TransactionError) as caught:
            self._propose(_Balance(Decimal("-500000")))

        assert caught.value.status == 422
        assert getattr(caught.value, "code", None) != "INSUFFICIENT_DATA"

    @pytest.mark.parametrize("plan_id", [1, 2, 4])
    def test_the_balance_is_read_only_for_the_current_plan(self, plan_id):
        balance = _Balance(Decimal("4000000"))

        with pytest.raises(TransactionError) as caught:
            self._propose(balance, plan_id=plan_id)

        assert caught.value.status == 409
        assert balance.calls == []

    @pytest.mark.parametrize("plan_id", [1, 2, 4])
    def test_the_simulation_reads_the_balance_only_for_the_current_plan(self, plan_id):
        balance = _Balance(Decimal("4000000"))
        service = PurchaseImpactService(
            _Repository(_owner_plans()), balance_source=balance, today=lambda: TODAY
        )

        with pytest.raises(TransactionError):
            service.simulate(_impact(plan_id))

        assert balance.calls == []


def test_the_plan_endpoints_propose_from_the_shared_balance_adapter():
    from types import SimpleNamespace

    from app.api.v1.endpoints.budget_plans import get_budget_plan_service
    from app.infrastructure.repositories.plan_balance import (
        SupabasePlanBalanceSource,
    )

    service = get_budget_plan_service(SimpleNamespace(client=None, user_id="u"))

    assert isinstance(service.balance_source, SupabasePlanBalanceSource)
    assert service.balance_source is service.spending_source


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

    @pytest.mark.asyncio
    async def test_the_rebalance_tool_proposes_from_the_shared_adapter(
        self, registry, monkeypatch
    ):
        import app.infrastructure.repositories.plan_balance as plan_balance

        tools, repository = registry
        balance = _Balance(None)
        monkeypatch.setattr(
            plan_balance, "SupabasePlanBalanceSource", lambda client, user_id: balance
        )

        outcome = await tools.run(
            ToolCall(
                name="confirm_and_rebalance_budget",
                arguments={
                    "plan_id": 3,
                    "expected_version": 1,
                    "current_day": 3,
                    "purchase_amount": "100000",
                    "idempotency_key": str(uuid4()),
                },
            )
        )

        assert balance.calls == [(3, 3)]
        assert outcome.error_code == "INSUFFICIENT_DATA"
        assert "Chưa đủ dữ liệu" in outcome.error
        assert repository.rebalanced == []

    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        ("price", "expensive"),
        # Plan 3: 10% of B_spendable 5,600,000 is 560,000, below 3 x 800,000.
        [("560000", True), ("559999.99", False)],
    )
    async def test_the_simulation_trace_records_the_large_purchase_label(
        self, registry, monkeypatch, price, expensive
    ):
        import app.infrastructure.repositories.plan_balance as plan_balance
        from app.application.chat import _outcome_payload

        tools, _ = registry
        balance = _Balance(Decimal("4000000"))
        monkeypatch.setattr(
            plan_balance, "SupabasePlanBalanceSource", lambda client, user_id: balance
        )

        outcome = await tools.run(
            ToolCall(
                name="simulate_purchase_impact",
                arguments={
                    "plan_id": 3,
                    "current_day": 3,
                    "item_name": "Tai nghe",
                    "price": price,
                },
            )
        )

        trace = _outcome_payload(outcome)
        assert trace["large_purchase_policy"] == "large-purchase-v1"
        assert trace["is_expensive"] is expensive
        assert trace["remaining_balance"] == "4000000"
        assert trace["remaining_days"] == 5
        assert trace["source_revision"] is None
