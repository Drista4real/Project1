"""The services and chat tools only act on the owner's current plan.

Overlapping open plans used to be read one by one, so the same expense was
taken off every plan, and the chat could pick any plan id. Now the
simulation and the chat rebalance refuse every plan but the current one.
"""

import itertools
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from unittest.mock import Mock
from uuid import UUID

import pytest

import app.api.v1.chat_tools as chat_tools
from app.application.budget_plan import (
    NEGATIVE_AVAILABLE_MESSAGE,
    NOT_CURRENT_PLAN_MESSAGE,
    PURCHASE_NEEDS_A_PLAN_MESSAGE,
    BudgetPlanService,
    PurchaseImpactService,
)
from app.domain.budget_plan import (
    LOCAL_TIMEZONE,
    OPEN_PLAN_STATUSES,
    BudgetPlan,
    EnvelopeCapacity,
    PlanGroup,
    PurchaseImpactRequest,
    StoredProposal,
    is_plan_expired,
    local_date,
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
    """An in-memory store of one owner's plans that expires like the real one.

    The database expires on its own clock; here that clock reads ``today``.
    """

    def __init__(self, plans: list[BudgetPlan], today: date = TODAY) -> None:
        self.plans = {plan.id: plan for plan in plans}
        self.today = today
        self.get_calls: list[int] = []

    def get(self, plan_id: int) -> BudgetPlan:
        self.get_calls.append(plan_id)
        if plan_id not in self.plans:
            raise TransactionError(404, "Budget plan not found")
        return self.plans[plan_id]

    def groups_on(self, plan_id: int, day: date):
        return self.plans[plan_id].groups

    def expire_overdue(self) -> int:
        overdue = [
            plan
            for plan in self.plans.values()
            if plan.status in OPEN_PLAN_STATUSES and is_plan_expired(plan, self.today)
        ]
        for plan in overdue:
            self.plans[plan.id] = plan.model_copy(update={"status": "EXPIRED"})
        return len(overdue)

    def list_plans(self, active_only, limit, offset) -> dict:
        if active_only:
            self.expire_overdue()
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

    def finance_revision(self) -> int:
        # No write lands while a test reads, so the revision never moves.
        return 0

    def wallet(self, account_id: int) -> dict | None:
        owned = {"id": 7, "name": "Tiền mặt", "is_archived": False}
        return owned if account_id == 7 else None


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

        review, stored = service.create_proposal(
            3, Decimal("100000"), source_revision=0, group_key="lifestyle"
        )
        assert stored is None
        proposal = review.proposal
        assert proposal is not None

        assert proposal.remaining_days == 5

    def test_another_plan_is_refused(self):
        service = BudgetPlanService(_Repository(_owner_plans()), today=lambda: TODAY)

        with pytest.raises(TransactionError) as caught:
            service.create_proposal(
                2, Decimal("100000"), source_revision=0, group_key="lifestyle"
            )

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
    def _review(balance: _Balance, plan_id: int = 3, amount: str = "100000"):
        service = BudgetPlanService(
            _Repository(_owner_plans()), balance_source=balance, today=lambda: TODAY
        )
        review, stored = service.create_proposal(
            plan_id, Decimal(amount), source_revision=0, group_key="lifestyle"
        )
        assert stored is None
        return review

    def test_spending_less_than_the_pace_leaves_more_to_spread(self):
        # E = 1,000,000 so R = 4,600,000; A = 3,500,000 over 5 days.
        # The day ratio would give (4,000,000 - 1,100,000) / 5 = 580,000.
        review = self._review(_Balance(Decimal("4600000")), amount="1100000")

        assert review.proposal is not None
        assert review.proposal.daily_allowance_after == Decimal("700000.00")

    def test_spending_more_than_the_pace_leaves_less_to_spread(self):
        # E = 2,000,000 so R = 3,600,000; A = 3,500,000 over 5 days.
        # The day ratio would give (4,000,000 - 100,000) / 5 = 780,000.
        review = self._review(_Balance(Decimal("3600000")))

        assert review.proposal is not None
        assert review.proposal.daily_allowance_after == Decimal("700000.00")

    def test_simulation_and_proposal_read_the_same_balance(self):
        balance = _Balance(Decimal("3600000"))
        repository = _Repository(_owner_plans())
        simulated = PurchaseImpactService(
            repository, balance_source=balance, today=lambda: TODAY
        ).simulate(
            PurchaseImpactRequest(plan_id=3, current_day=3, amount=Decimal("100000"))
        )
        review, _ = BudgetPlanService(
            repository, balance_source=balance, today=lambda: TODAY
        ).create_proposal(
            3, Decimal("100000"), source_revision=0, group_key="lifestyle"
        )
        proposed = review.proposal
        assert proposed is not None

        assert balance.calls == [(3, 3), (3, 3)]
        assert simulated.daily_allowance_after == proposed.daily_allowance_after

    def test_simulation_uses_the_current_plan_day_when_client_day_is_stale(self):
        # Plan 3 starts on November 3, so TODAY is day 3 and n must be 5.
        # With R = 1,200,000 and P = 100,000, the exact capacity is 220,000,
        # above the 200,000 floor; day 1 would falsely mark it below floor.
        service = PurchaseImpactService(
            _Repository(_owner_plans()),
            balance_source=_Balance(Decimal("1200000")),
            today=lambda: TODAY,
        )

        result = service.simulate(
            PurchaseImpactRequest(
                plan_id=3, current_day=1, amount=Decimal("100000")
            )
        )

        assert result.remaining_days == 5
        assert result.risk_level == "NORMAL"

    def test_an_unknown_balance_is_insufficient_data(self):
        with pytest.raises(TransactionError) as caught:
            self._review(_Balance(None))

        assert caught.value.status == 422
        assert caught.value.code == "INSUFFICIENT_DATA"

    def test_without_a_balance_source_there_is_no_day_ratio_fallback(self):
        service = BudgetPlanService(_Repository(_owner_plans()), today=lambda: TODAY)

        with pytest.raises(TransactionError) as caught:
            service.create_proposal(
                3, Decimal("100000"), source_revision=0, group_key="lifestyle"
            )

        assert caught.value.code == "INSUFFICIENT_DATA"

    def test_the_proposal_uses_the_server_day(self):
        # Plan 3 lasts seven days. Today is its third day, leaving five.
        balance = _Balance(Decimal("3600000"))
        service = BudgetPlanService(
            _Repository(_owner_plans()), balance_source=balance, today=lambda: TODAY
        )

        review, stored = service.create_proposal(
            3, Decimal("100000"), source_revision=0, group_key="lifestyle"
        )
        assert stored is None
        proposal = review.proposal
        assert proposal is not None

        assert balance.calls == [(3, 3)]
        assert proposal.remaining_days == 5
        assert proposal.daily_allowance_after == Decimal("700000.00")

    @pytest.mark.parametrize("client_day", [8, 30])
    def test_the_simulation_ignores_a_client_day_outside_the_plan(self, client_day):
        balance = _Balance(Decimal("3600000"))
        service = PurchaseImpactService(
            _Repository(_owner_plans()), balance_source=balance, today=lambda: TODAY
        )

        result = service.simulate(
            PurchaseImpactRequest(
                plan_id=3, current_day=client_day, amount=Decimal("100000")
            )
        )

        assert balance.calls == [(3, 3)]
        assert result.remaining_days == 5

    def test_a_plan_without_today_s_allocation_is_insufficient_data(self):
        # The plan still shows a split, but today has no complete allocation.
        repository = _Repository(_owner_plans())
        repository.groups_on = lambda plan_id, day: ()
        balance = _Balance(Decimal("4000000"))
        service = BudgetPlanService(
            repository, balance_source=balance, today=lambda: TODAY
        )

        with pytest.raises(TransactionError) as caught:
            service.create_proposal(
                3, Decimal("100000"), source_revision=0, group_key="lifestyle"
            )

        assert caught.value.code == "INSUFFICIENT_DATA"

    def test_the_simulation_without_today_s_allocation_is_insufficient_data(self):
        repository = _Repository(_owner_plans())
        repository.groups_on = lambda plan_id, day: ()
        service = PurchaseImpactService(
            repository,
            balance_source=_Balance(Decimal("4000000")),
            today=lambda: TODAY,
        )

        result = service.simulate(_impact(3))

        assert result.level == "INSUFFICIENT_DATA"
        assert result.remaining_balance is None

    def test_the_engine_uses_today_s_groups_not_the_displayed_ones(self):
        # The plan shows 800,000 a day; today's rows hold 500,000.
        today_groups = (
            PlanGroup(
                group_key="lifestyle",
                pillar="wants",
                daily_amount=Decimal("500000"),
                total_amount=Decimal("500000"),
            ),
        )
        repository = _Repository(_owner_plans())
        days: list[tuple[int, date]] = []

        def groups_on(plan_id, day):
            days.append((plan_id, day))
            return today_groups

        repository.groups_on = groups_on
        balance = _Balance(Decimal("4000000"))

        review, _ = BudgetPlanService(
            repository, balance_source=balance, today=lambda: TODAY
        ).create_proposal(
            3, Decimal("100000"), source_revision=0, group_key="lifestyle"
        )
        proposal = review.proposal
        assert proposal is not None
        impact = PurchaseImpactService(
            repository, balance_source=balance, today=lambda: TODAY
        ).simulate(_impact(3))

        assert days == [(3, TODAY), (3, TODAY)]
        assert proposal.daily_allowance_before == Decimal("500000.00")
        # A = 3,900,000 over 5 days is 780,000 a day, above today's 500,000.
        assert impact.needs_rebalance is False

    def test_a_day_past_the_plan_read_is_insufficient_data(self):
        # Plan 3 is current in the listing, but the version read next lasts
        # only 2 days (its duration changed in between), so today, its day 3,
        # is outside it.
        repository = _Repository(_owner_plans())
        shortened = repository.plans[3].model_copy(update={"duration_days": 2})
        repository.get = lambda plan_id: shortened
        balance = _Balance(Decimal("4000000"))

        with pytest.raises(TransactionError) as proposed:
            BudgetPlanService(
                repository, balance_source=balance, today=lambda: TODAY
            ).create_proposal(
                3, Decimal("100000"), source_revision=0, group_key="lifestyle"
            )
        with pytest.raises(TransactionError) as simulated:
            PurchaseImpactService(
                repository, balance_source=balance, today=lambda: TODAY
            ).simulate(_impact(3))

        assert proposed.value.code == "INSUFFICIENT_DATA"
        assert simulated.value.code == "INSUFFICIENT_DATA"
        assert balance.calls == []

    def test_a_negative_remaining_balance_is_infeasible(self):
        review = self._review(_Balance(Decimal("-500000")))

        assert review.remaining_balance == Decimal("-500000")
        assert review.infeasible_reason == NEGATIVE_AVAILABLE_MESSAGE
        assert review.proposal is None

    @pytest.mark.parametrize("plan_id", [1, 2, 4])
    def test_the_balance_is_read_only_for_the_current_plan(self, plan_id):
        balance = _Balance(Decimal("4000000"))

        with pytest.raises(TransactionError) as caught:
            self._review(balance, plan_id=plan_id)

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


#: Two reads of the clock on each side of 00:00 in Vietnam, 2026-11-06.
_BEFORE_MIDNIGHT = datetime(2026, 11, 5, 23, 59, 59, 999999, tzinfo=LOCAL_TIMEZONE)
_AFTER_MIDNIGHT = datetime(2026, 11, 6, 0, 0, tzinfo=LOCAL_TIMEZONE)


def _ticking_clock():
    """A clock whose every read is later: the first is just before midnight."""
    moments = itertools.chain(
        [_BEFORE_MIDNIGHT],
        (_AFTER_MIDNIGHT + timedelta(seconds=step) for step in itertools.count()),
    )
    return lambda: next(moments)


class TestOneMomentPerRequest:
    """Every read of a request uses the moment taken when it starts.

    A plan, its allocation and E read at different moments around 00:00 in
    Vietnam would mix today's allocation with yesterday's spending.
    """

    @pytest.mark.parametrize(
        "build", ["get_budget_plan_service", "get_purchase_impact_service"]
    )
    def test_the_endpoint_services_share_one_moment(self, monkeypatch, build):
        from types import SimpleNamespace

        import app.api.v1.endpoints.budget_plans as endpoints

        monkeypatch.setattr(
            endpoints, "current_moment", _ticking_clock(), raising=False
        )

        service = getattr(endpoints, build)(SimpleNamespace(client=None, user_id="u"))

        assert service.repository.clock() == _BEFORE_MIDNIGHT
        assert service.balance_source.clock() == _BEFORE_MIDNIGHT
        assert service.repository.clock() == _BEFORE_MIDNIGHT
        assert service.today() == date(2026, 11, 5)

    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        ("tool", "arguments"),
        [
            (
                "simulate_purchase_impact",
                {"item_name": "Tai", "price": "1"},
            ),
        ],
    )
    async def test_the_chat_tools_share_one_moment(self, monkeypatch, tool, arguments):
        import app.infrastructure.repositories.plan_balance as plan_balance

        clocks: dict[str, object] = {}
        repository = _Repository(_owner_plans(date(2026, 11, 5)))

        def build_repository(client, user_id, clock=None):
            clocks["repository"] = clock
            return repository

        def build_balance(client, user_id, clock=None):
            clocks["balance"] = clock
            return _Balance(None)

        monkeypatch.setattr(
            chat_tools, "SupabaseBudgetPlanRepository", build_repository
        )
        monkeypatch.setattr(plan_balance, "SupabasePlanBalanceSource", build_balance)
        monkeypatch.setattr(
            chat_tools, "current_moment", _ticking_clock(), raising=False
        )
        tools = chat_tools.build_tool_registry(
            client=None, user_id="user-1", places=Mock()
        )

        outcome = await tools.run(ToolCall(name=tool, arguments=arguments))

        assert clocks["repository"] is not None and clocks["balance"] is not None
        assert clocks["repository"]() == _BEFORE_MIDNIGHT
        assert clocks["balance"]() == _BEFORE_MIDNIGHT
        # Plan 3 started on 2026-11-03, so the Vietnam day read is its day 3.
        assert "hiện hành" not in (outcome.error or "")


@pytest.fixture
def registry(monkeypatch):
    """A tool registry whose plan store is the in-memory owner store."""
    repository = _Repository(_owner_plans(local_today()))
    monkeypatch.setattr(
        chat_tools,
        "SupabaseBudgetPlanRepository",
        lambda client, user_id, **kwargs: repository,
    )
    tools = chat_tools.build_tool_registry(
        client=None, user_id="user-1", places=Mock()
    )
    return tools, repository


class TestChatToolsUseTheCurrentPlan:
    """The server, never the language model, picks the plan of a purchase."""

    @pytest.mark.asyncio
    async def test_the_simulation_tool_ignores_another_plan_id(
        self, registry, monkeypatch
    ):
        import app.infrastructure.repositories.plan_balance as plan_balance

        tools, _ = registry
        balance = _Balance(Decimal("4000000"))
        monkeypatch.setattr(
            plan_balance, "SupabasePlanBalanceSource", lambda *a, **k: balance
        )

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

        assert outcome.ok, outcome.error
        assert outcome.data["plan_id"] == 3
        assert balance.calls == [(3, 3)]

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
            plan_balance, "SupabasePlanBalanceSource", lambda *a, **k: balance
        )

        outcome = await tools.run(
            ToolCall(
                name="simulate_purchase_impact",
                arguments={"item_name": "Tai nghe", "price": price},
            )
        )

        trace = _outcome_payload(outcome)
        assert trace["large_purchase_policy"] == "large-purchase-v1"
        assert trace["is_expensive"] is expensive
        assert trace["remaining_balance"] == "4000000"
        assert trace["remaining_days"] == 5
        assert trace["source_revision"] is None


#: 03:00 UTC is 10:00 on 2026-11-05 in Vietnam: TODAY.
_TEN_AM = datetime(2026, 11, 5, 3, 0, tzinfo=UTC)

#: What the model names of a purchase; a proposal also names the wallet.
_PURCHASE = {"item_name": "Tai nghe", "price": "100000"}
_PURCHASE_TOOLS = {
    "simulate_purchase_impact": _PURCHASE,
    "propose_rebalance": {**_PURCHASE, "account_id": 7},
}


class _ToolRepository(_Repository):
    """The owner store and the one row propose_rebalance writes.

    Plans are listed in the order the test gives them, not sorted by id, so
    a test can put a wrong plan first.
    """

    def __init__(self, plans: list[BudgetPlan], today: date) -> None:
        super().__init__(plans, today)
        self.order = [plan.id for plan in plans]
        self.drafts: list = []

    def list_plans(self, active_only, limit, offset) -> dict:
        if active_only:
            self.expire_overdue()
        items = [
            self.plans[plan_id]
            for plan_id in self.order
            if not active_only or self.plans[plan_id].status in OPEN_PLAN_STATUSES
        ]
        return {
            "items": items[offset : offset + limit],
            "total": len(items),
            "limit": limit,
            "offset": offset,
        }

    def create_proposal(self, draft) -> StoredProposal:
        self.drafts.append(draft)
        return StoredProposal(
            id=UUID("00000000-0000-4000-8000-000000000003"),
            status="ACTIVE",
            expires_at=_TEN_AM + timedelta(minutes=10),
        )


def _purchase_tools(monkeypatch, plans: list[BudgetPlan], moment=_TEN_AM):
    """The registry over the in-memory owner store, read at ``moment``."""
    import app.infrastructure.repositories.plan_balance as plan_balance

    repository = _ToolRepository(plans, local_date(moment))
    balance = _Balance(Decimal("4000000"))
    monkeypatch.setattr(
        chat_tools, "SupabaseBudgetPlanRepository", lambda *a, **k: repository
    )
    monkeypatch.setattr(
        plan_balance, "SupabasePlanBalanceSource", lambda *a, **k: balance
    )
    monkeypatch.setattr(chat_tools, "current_moment", lambda: moment, raising=False)
    tools = chat_tools.build_tool_registry(client=None, user_id="u", places=Mock())
    return tools, repository, balance


def _purchase(tool: str, **said) -> ToolCall:
    return ToolCall(name=tool, arguments={**_PURCHASE_TOOLS[tool], **said})


@pytest.mark.parametrize("tool", list(_PURCHASE_TOOLS))
class TestThePurchaseToolsChooseTheCurrentPlan:
    """The model names the purchase; the server picks the plan and its day.

    The model cannot know the plan id. It used to guess one, and the user read
    "plan_id: Input should be greater than 0" or that the plan was not current.
    """

    @pytest.mark.asyncio
    async def test_a_call_without_a_plan_uses_the_current_plan(self, monkeypatch, tool):
        tools, repository, balance = _purchase_tools(monkeypatch, _owner_plans())

        outcome = await tools.run(_purchase(tool))

        assert outcome.ok, outcome.error
        assert outcome.data["plan_id"] == 3
        # Plan 3 started on 2026-11-03, so today is its day 3.
        assert balance.calls == [(3, 3)]
        if tool == "propose_rebalance":
            assert [draft.plan_id for draft in repository.drafts] == [3]

    @pytest.mark.asyncio
    async def test_without_a_current_plan_the_server_says_so(self, monkeypatch, tool):
        # One plan has expired and the other has not started.
        plans = [
            _plan(1, TODAY - timedelta(days=35)),
            _plan(4, TODAY + timedelta(days=5)),
        ]
        tools, repository, balance = _purchase_tools(monkeypatch, plans)

        outcome = await tools.run(_purchase(tool))

        assert not outcome.ok
        assert outcome.error == PURCHASE_NEEDS_A_PLAN_MESSAGE
        assert balance.calls == []
        assert repository.drafts == []

    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        ("plans", "current"),
        [
            pytest.param(
                [
                    _plan(7, TODAY - timedelta(days=4)),
                    _plan(3, TODAY - timedelta(days=2)),
                ],
                3,
                id="latest-start",
            ),
            pytest.param(
                [
                    _plan(5, TODAY - timedelta(days=2)),
                    _plan(6, TODAY - timedelta(days=2)),
                ],
                6,
                id="same-start-larger-id",
            ),
            pytest.param(
                [
                    _plan(3, TODAY - timedelta(days=2)),
                    _plan(9, TODAY + timedelta(days=1)),
                ],
                3,
                id="future-start-ignored",
            ),
        ],
    )
    # Each case is listed both ways, so a wrong plan comes first in one of them.
    @pytest.mark.parametrize("listing", ["as-given", "reversed"])
    async def test_overlapping_plans_give_one_current_plan(
        self, monkeypatch, tool, plans, current, listing
    ):
        listed = plans if listing == "as-given" else plans[::-1]
        tools, _, balance = _purchase_tools(monkeypatch, listed)

        outcome = await tools.run(_purchase(tool))

        assert outcome.ok, outcome.error
        assert outcome.data["plan_id"] == current
        assert [plan_id for plan_id, _ in balance.calls] == [current]

    @pytest.mark.asyncio
    async def test_a_plan_and_day_from_the_model_change_nothing(
        self, monkeypatch, tool
    ):
        tools, _, balance = _purchase_tools(monkeypatch, _owner_plans())

        outcome = await tools.run(_purchase(tool, plan_id=2, current_day=1))

        assert outcome.ok, outcome.error
        assert outcome.data["plan_id"] == 3
        assert balance.calls == [(3, 3)]
        assert "plan_id" not in outcome.arguments
        assert "current_day" not in outcome.arguments

    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        ("moment", "chosen"),
        [(_BEFORE_MIDNIGHT, True), (_AFTER_MIDNIGHT, False)],
        ids=["last-day-is-today", "last-day-was-yesterday"],
    )
    async def test_a_plan_stays_current_through_its_last_day(
        self, monkeypatch, tool, moment, chosen
    ):
        # Plan 3 lasts 7 days from 2026-10-30: its last day is 2026-11-05.
        plans = [_plan(3, date(2026, 10, 30))]
        tools, _, balance = _purchase_tools(monkeypatch, plans, moment)

        outcome = await tools.run(_purchase(tool))

        if chosen:
            assert outcome.ok, outcome.error
            assert balance.calls == [(3, 7)]
        else:
            assert outcome.error == PURCHASE_NEEDS_A_PLAN_MESSAGE
            assert balance.calls == []

    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        ("plan_id", "message"),
        [(0, "Input should be greater than 0"), (1, NOT_CURRENT_PLAN_MESSAGE)],
        ids=["zero", "not-current"],
    )
    async def test_the_two_errors_users_met_are_gone(
        self, monkeypatch, tool, plan_id, message
    ):
        tools, _, _ = _purchase_tools(monkeypatch, _owner_plans())

        outcome = await tools.run(_purchase(tool, plan_id=plan_id))

        assert outcome.ok, outcome.error
        assert message not in (outcome.error or "")
