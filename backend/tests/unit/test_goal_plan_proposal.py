"""Reading a goal plan's inputs and storing its proposal (ADR 0018).

The current plan runs from 2026-12-01 to 2026-12-31 and today is 2026-12-10,
so the goal plan starts on 2026-12-11 with n = 21. The goal is ADR 0018's
example: G = 10,000,000.00 by 2027-03-31 (D = 111), so the savings target is
1,891,891.90; with R = 6,000,000.00, today's allocation 300,000.00, today's
spending 120,000.00 and 2,000,000.00 of the 3,000,000.00 fixed expenses
marked, the goal plan's income is 6,820,000.00.
"""

from datetime import UTC, date, datetime
from decimal import Decimal
from uuid import UUID

import httpx
import pytest
from postgrest.exceptions import APIError
from supabase import ClientOptions, create_client

from app.application.budget_plan import InsufficientPlanData
from app.application.goal_plan import (
    FUTURE_PLAN_MESSAGE,
    GOAL_NEEDS_A_PLAN_MESSAGE,
    SAVED_NOT_THIS_GOAL_MESSAGE,
    GoalPlanService,
)
from app.domain.budget_plan import (
    LOCAL_TIMEZONE,
    OPEN_PLAN_STATUSES,
    BudgetPlan,
    EnvelopeCapacity,
    PlanGroup,
    ProposalDraft,
    SpendingSnapshot,
    StoredProposal,
)
from app.domain.goal_plan import GoalPlanInputs, review_goal_plan
from app.domain.transactions import TransactionError
from app.infrastructure.repositories.budget_plans import SupabaseBudgetPlanRepository
from app.infrastructure.repositories.plan_balance import (
    SupabasePlanBalanceSource,
    spending_snapshot,
)

TODAY = date(2026, 12, 10)
STORED_ID = UUID("00000000-0000-4000-8000-0000000000a1")


def _plan(**overrides) -> BudgetPlan:
    payload = {
        "id": 5,
        "title": "Tháng 12",
        "status": "ACTIVE",
        "total_income": Decimal("15000000"),
        "duration_days": 31,
        "savings_target": Decimal("500000"),
        "fixed_expenses": Decimal("3000000"),
        "start_date": date(2026, 12, 1),
        "spendable_budget": Decimal("9000000"),
        "daily_allowance": Decimal("300000"),
        "survival_floor": Decimal("96774.19"),
        "plan_version": 2,
        "config_version": "budget-engine-v1",
        "groups": (),
    }
    payload.update(overrides)
    return BudgetPlan(**payload)


def _group(key: str, pillar: str, amount: str) -> PlanGroup:
    return PlanGroup(
        group_key=key,
        pillar=pillar,
        daily_amount=Decimal(amount),
        total_amount=Decimal(amount),
    )


TODAY_GROUPS = (
    _group("food", "needs", "150000"),
    _group("transport", "needs", "50000"),
    _group("lifestyle", "wants", "100000"),
)

SNAPSHOT = SpendingSnapshot(
    remaining_balance=Decimal("6000000.00"),
    marked_fixed=Decimal("2000000.00"),
    today_spent=Decimal("120000.00"),
)

#: The owner's stored goals; another user's goal is simply not here.
GOALS = {
    7: {
        "id": 7,
        "name": "Đà Lạt",
        "target_amount": "10000000.00",
        "current_amount": "0.00",
        "target_date": "2027-03-31",
        "status": "in_progress",
    },
    8: {
        "id": 8,
        "name": "Laptop",
        "target_amount": "20000000.00",
        "current_amount": "2000000.00",
        "target_date": None,
        "status": "in_progress",
    },
    9: {
        "id": 9,
        "name": "Đã đủ",
        "target_amount": "10000000.00",
        "current_amount": "10000000.00",
        "target_date": "2027-03-31",
        "status": "in_progress",
    },
}


class _Repository:
    """One owner; every call is recorded in order."""

    def __init__(self, plans=None, capacity=None) -> None:
        self.plans = plans if plans is not None else [_plan()]
        self.capacity = capacity
        self.calls: list[str] = []
        self.drafts: list[ProposalDraft] = []
        self.months: list[date] = []

    def list_plans(self, active_only, limit, offset) -> dict:
        self.calls.append("list_plans")
        items = [plan for plan in self.plans if plan.status in OPEN_PLAN_STATUSES]
        return {"items": items, "total": len(items), "limit": limit, "offset": offset}

    def groups_on(self, plan_id: int, day: date):
        self.calls.append("groups_on")
        assert day == TODAY
        return TODAY_GROUPS

    def goal(self, goal_id: int) -> dict | None:
        self.calls.append(f"goal:{goal_id}")
        return GOALS.get(goal_id)

    def envelope_capacity(self, month: date) -> dict[str, EnvelopeCapacity]:
        self.calls.append("envelope_capacity")
        self.months.append(month)
        return self.capacity or {}

    def finance_revision(self) -> int:
        self.calls.append("finance_revision")
        return 17

    def create_proposal(self, draft: ProposalDraft) -> StoredProposal:
        self.calls.append("create_proposal")
        self.drafts.append(draft)
        return StoredProposal(
            id=STORED_ID,
            status="ACTIVE",
            expires_at=datetime(2026, 12, 10, 3, 10, tzinfo=UTC),
        )


class _Spending:
    def __init__(self, snapshot: SpendingSnapshot | None, calls: list[str]) -> None:
        self.snapshot = snapshot
        self.calls = calls

    def spending_snapshot(self, plan: BudgetPlan) -> SpendingSnapshot | None:
        self.calls.append(f"spending_snapshot:{plan.id}")
        return self.snapshot


def _service(snapshot=SNAPSHOT, **repository_args):
    repository = _Repository(**repository_args)
    service = GoalPlanService(
        repository,
        spending_source=_Spending(snapshot, repository.calls),
        today=lambda: TODAY,
    )
    return service, repository


def _new_goal(**overrides) -> dict:
    request = {
        "source_revision": 17,
        "goal_id": None,
        "name": "Đà Lạt",
        "target_amount": Decimal("10000000.00"),
        "target_date": date(2027, 3, 31),
    }
    request.update(overrides)
    return request


def _stored_goal(goal_id: int, **overrides) -> dict:
    """A request for a stored goal: the model names only the goal."""
    return _new_goal(
        goal_id=goal_id, name=None, target_amount=None, target_date=None, **overrides
    )


def _engine(**overrides):
    """The engine on the inputs the service must read, for comparison."""
    inputs = {
        "today": TODAY,
        "current_plan_last_day": date(2026, 12, 31),
        "remaining_balance": Decimal("6000000.00"),
        "today_allocation": {
            "food": Decimal("150000"),
            "transport": Decimal("50000"),
            "lifestyle": Decimal("100000"),
        },
        "today_spent": Decimal("120000.00"),
        "fixed_expenses": Decimal("3000000"),
        "marked_fixed": Decimal("2000000.00"),
        "target_amount": Decimal("10000000.00"),
        "current_amount": Decimal("0"),
        "target_date": date(2027, 3, 31),
        "category_limits": {"needs": Decimal("0"), "wants": Decimal("0")},
    }
    inputs.update(overrides)
    return review_goal_plan(GoalPlanInputs(**inputs))


class TestTheProposalIsTheEngineSReview:
    def test_the_adr_example_is_stored_with_the_engine_s_figures(self):
        service, repository = _service()

        preview = service.create_proposal(**_new_goal())

        expected = _engine()
        assert preview.review == expected
        assert expected.savings_target == Decimal("1891891.90")
        assert expected.total_income == Decimal("6820000.00")
        (draft,) = repository.drafts
        assert draft.kind == "GOAL"
        assert (draft.plan_id, draft.plan_version, draft.source_revision) == (5, 2, 17)
        assert draft.local_date == TODAY
        assert draft.amount == expected.savings_target
        assert draft.algorithm_version == "goal-plan-v1"
        assert draft.floor_acknowledgement_required is False
        apply, cancel = draft.options
        assert apply["option_id"] == "APPLY" and apply["action"] == "APPLY"
        # The confirmation compares exactly this jsonb and this R.
        assert apply["review"] == expected.model_dump(mode="json")
        assert apply["remaining_balance"] == "6000000.00"
        assert cancel["option_id"] == "CANCEL" and "review" not in cancel
        assert preview.stored is not None and preview.stored.id == STORED_ID

    def test_a_new_goal_is_stored_as_the_user_reviewed_it(self):
        service, repository = _service()

        service.create_proposal(**_new_goal())

        draft = repository.drafts[0]
        assert draft.goal_id is None
        assert draft.goal_name == "Đà Lạt"
        assert draft.goal_target_amount == Decimal("10000000.00")
        assert draft.goal_current_amount == Decimal("0")
        assert draft.goal_target_date == date(2027, 3, 31)
        assert draft.goal_saved_amount is None

    def test_the_inputs_are_read_once_then_the_revision_then_the_proposal(self):
        service, repository = _service()

        service.create_proposal(**_new_goal())

        assert repository.calls.count("spending_snapshot:5") == 1
        assert repository.calls.count("finance_revision") == 1
        assert repository.calls.index("finance_revision") > repository.calls.index(
            "spending_snapshot:5"
        )
        assert repository.calls[-1] == "create_proposal"

    def test_the_limits_are_those_of_tomorrow_s_month(self):
        capacity = {
            "needs": EnvelopeCapacity(
                pillar="needs", category_limit_total=Decimal("2100000")
            ),
            "culture": EnvelopeCapacity(
                pillar="culture", category_limit_total=Decimal("99999999")
            ),
        }
        service, repository = _service(capacity=capacity)

        preview = service.create_proposal(**_new_goal())

        assert repository.months == [date(2026, 12, 11)]
        # Culture holds no group and wants has no limit: it reads as 0.
        assert preview.review == _engine(
            category_limits={"needs": Decimal("2100000"), "wants": Decimal("0")}
        )

    def test_below_the_floor_the_apply_option_has_its_own_id(self):
        service, repository = _service(
            snapshot=SNAPSHOT.model_copy(update={"marked_fixed": Decimal("0")})
        )

        preview = service.create_proposal(
            **_new_goal(target_amount=Decimal("20000000.00"))
        )

        assert preview.review.level == "BELOW_FLOOR"
        draft = repository.drafts[0]
        assert draft.floor_acknowledgement_required is True
        assert draft.options[0]["option_id"] == "APPLY_BELOW_FLOOR"
        # 142,857.14 × 21 − (5,820,000 − 3,783,783.79).
        assert preview.floor_shortfall == Decimal("963783.73")

    def test_above_the_floor_there_is_no_shortfall(self):
        service, _ = _service()

        assert service.create_proposal(**_new_goal()).floor_shortfall is None


class TestNothingIsStoredWithoutAnOptionToApply:
    def test_a_deadline_of_today_stores_nothing(self):
        service, repository = _service()

        preview = service.create_proposal(**_new_goal(target_date=TODAY))

        assert preview.review.not_applicable_reason == "DEADLINE_NOT_AFTER_TODAY"
        assert preview.review.level is None
        assert repository.drafts == []
        assert preview.stored is None

    def test_a_reached_goal_stores_nothing(self):
        service, repository = _service()

        preview = service.create_proposal(**_stored_goal(9))

        assert preview.review.not_applicable_reason == "GOAL_REACHED"
        assert repository.drafts == []

    def test_a_plan_that_ends_today_has_no_days_left(self):
        service, repository = _service(plans=[_plan(duration_days=10)])

        preview = service.create_proposal(**_new_goal())

        assert preview.review.not_applicable_reason == "NO_DAYS_LEFT"
        assert repository.drafts == []

    def test_an_infeasible_goal_stores_nothing(self):
        service, repository = _service(
            snapshot=SNAPSHOT.model_copy(update={"remaining_balance": Decimal("1000")})
        )

        preview = service.create_proposal(**_new_goal())

        assert preview.review.level == "INFEASIBLE"
        assert preview.review.infeasible_reason == "NO_SPENDABLE_MONEY"
        assert repository.drafts == []
        assert preview.stored is None


class TestThePlanItReplaces:
    def test_without_a_current_plan_nothing_is_stored(self):
        service, repository = _service(plans=[])

        with pytest.raises(TransactionError) as caught:
            service.create_proposal(**_new_goal())

        assert (caught.value.status, caught.value.message) == (
            409,
            GOAL_NEEDS_A_PLAN_MESSAGE,
        )
        assert repository.drafts == []

    def test_an_open_plan_starting_after_today_is_refused(self):
        later = _plan(id=6, start_date=date(2026, 12, 20), duration_days=12)
        service, repository = _service(plans=[_plan(), later])

        with pytest.raises(TransactionError) as caught:
            service.create_proposal(**_new_goal())

        assert (caught.value.status, caught.value.message) == (
            409,
            FUTURE_PLAN_MESSAGE,
        )
        assert "spending_snapshot:5" not in repository.calls
        assert repository.drafts == []

    def test_the_replaced_goal_is_named(self):
        service, _ = _service(plans=[_plan(goal_id=8)])

        preview = service.create_proposal(**_new_goal())

        assert preview.replaced_goal_name == "Laptop"

    def test_the_same_goal_replaces_none(self):
        service, _ = _service(plans=[_plan(goal_id=7)])

        preview = service.create_proposal(**_stored_goal(7))

        assert preview.replaced_goal_name is None


class TestAStoredGoal:
    def test_its_fields_are_read_not_taken_from_the_model(self):
        service, repository = _service()

        service.create_proposal(**{**_stored_goal(7), "name": "Đi chơi"})

        draft = repository.drafts[0]
        assert (draft.goal_id, draft.goal_name) == (7, "Đà Lạt")
        assert draft.goal_target_amount == Decimal("10000000.00")
        assert draft.goal_target_date == date(2027, 3, 31)

    def test_the_same_amount_and_date_are_accepted(self):
        service, repository = _service()

        service.create_proposal(**_new_goal(goal_id=7))

        assert len(repository.drafts) == 1

    @pytest.mark.parametrize(
        "changes",
        [{"target_amount": Decimal("1")}, {"target_date": date(2027, 6, 1)}],
        ids=["amount", "date"],
    )
    def test_another_amount_or_date_is_refused(self, changes):
        service, repository = _service()

        with pytest.raises(TransactionError) as caught:
            service.create_proposal(**_new_goal(goal_id=7, **changes))

        assert caught.value.status == 422
        assert repository.drafts == []

    def test_a_goal_without_a_date_takes_the_user_s(self):
        service, repository = _service()

        service.create_proposal(**{**_stored_goal(8), "target_date": date(2027, 6, 30)})

        draft = repository.drafts[0]
        assert draft.goal_target_date == date(2027, 6, 30)
        assert draft.goal_current_amount == Decimal("2000000.00")

    def test_a_goal_without_any_date_asks_for_one(self):
        service, repository = _service()

        with pytest.raises(TransactionError) as caught:
            service.create_proposal(**_stored_goal(8))

        assert caught.value.status == 422
        assert repository.drafts == []

    def test_another_user_s_goal_is_refused(self):
        service, repository = _service()

        with pytest.raises(TransactionError) as caught:
            service.create_proposal(**_stored_goal(99))

        assert caught.value.status == 422
        assert repository.drafts == []


class TestTheSavedAmount:
    def test_x_is_the_target_of_the_plan_that_names_the_goal(self):
        service, repository = _service(plans=[_plan(goal_id=7)])

        preview = service.create_proposal(**_stored_goal(7, saved_previous_target=True))

        assert repository.drafts[0].goal_saved_amount == Decimal("500000")
        assert preview.review == _engine(saved_amount=Decimal("500000"))

    @pytest.mark.parametrize("plan_goal", [None, 8])
    def test_x_is_refused_when_the_plan_names_another_goal(self, plan_goal):
        service, repository = _service(plans=[_plan(goal_id=plan_goal)])

        with pytest.raises(TransactionError) as caught:
            service.create_proposal(**_stored_goal(7, saved_previous_target=True))

        assert (caught.value.status, caught.value.message) == (
            422,
            SAVED_NOT_THIS_GOAL_MESSAGE,
        )
        assert repository.drafts == []

    def test_a_new_goal_has_no_x(self):
        service, repository = _service(plans=[_plan(goal_id=7)])

        with pytest.raises(TransactionError):
            service.create_proposal(**_new_goal(saved_previous_target=True))

        assert repository.drafts == []

    def test_a_plan_that_set_nothing_aside_saved_nothing(self):
        service, repository = _service(
            plans=[_plan(goal_id=7, savings_target=Decimal("0"))]
        )

        service.create_proposal(**_stored_goal(7, saved_previous_target=True))

        assert repository.drafts[0].goal_saved_amount is None


class TestTheInputsMatchTheSourcePlan:
    """ADR 0018: the reader checks its inputs against the running plan."""

    @pytest.mark.parametrize(
        "snapshot",
        [
            SNAPSHOT.model_copy(update={"remaining_balance": Decimal("9000000.01")}),
            SNAPSHOT.model_copy(update={"marked_fixed": Decimal("-1")}),
            SNAPSHOT.model_copy(update={"today_spent": Decimal("-1")}),
        ],
        ids=["r-above-spendable", "negative-marked", "negative-today"],
    )
    def test_an_input_the_plan_cannot_have_produced_is_refused(self, snapshot):
        service, repository = _service(snapshot=snapshot)

        with pytest.raises(InsufficientPlanData):
            service.create_proposal(**_new_goal())

        assert repository.drafts == []

    def test_r_equal_to_the_spendable_budget_is_accepted(self):
        service, repository = _service(
            snapshot=SNAPSHOT.model_copy(
                update={"remaining_balance": Decimal("9000000")}
            )
        )

        service.create_proposal(**_new_goal())

        assert len(repository.drafts) == 1

    def test_an_income_above_the_source_plan_s_is_refused(self):
        # carry + fixed_new = 6,820,000 cannot come from a plan whose income
        # is 6,000,000.
        service, repository = _service(plans=[_plan(total_income=Decimal("6000000"))])

        with pytest.raises(InsufficientPlanData):
            service.create_proposal(**_new_goal())

        assert repository.drafts == []

    def test_an_unknown_balance_is_insufficient_data(self):
        service, repository = _service(snapshot=None)

        with pytest.raises(InsufficientPlanData):
            service.create_proposal(**_new_goal())

        assert repository.drafts == []


class TestTheFingerprintCoversTheGoal:
    @staticmethod
    def _fingerprint(plans=None, **request) -> str:
        service, repository = _service(plans=plans)
        service.create_proposal(**request)
        return repository.drafts[0].request_fingerprint

    def test_the_same_request_gives_the_same_fingerprint(self):
        assert self._fingerprint(**_new_goal()) == self._fingerprint(**_new_goal())

    @pytest.mark.parametrize(
        "changes",
        [
            {"name": "Nha Trang"},
            {"target_amount": Decimal("10000000.01")},
            {"target_date": date(2027, 4, 1)},
            {"goal_id": 7},
        ],
        ids=["name", "amount", "date", "goal"],
    )
    def test_another_goal_field_gives_another_fingerprint(self, changes):
        changed = _new_goal(**changes)

        assert self._fingerprint(**changed) != self._fingerprint(**_new_goal())

    def test_the_current_amount_changes_the_fingerprint(self):
        GOALS[10] = {**GOALS[7], "id": 10, "current_amount": "100.00"}
        try:
            raised = self._fingerprint(**_stored_goal(10))
        finally:
            del GOALS[10]
        GOALS[10] = GOALS[7] | {"id": 10}
        try:
            plain = self._fingerprint(**_stored_goal(10))
        finally:
            del GOALS[10]

        assert raised != plain

    def test_the_saved_amount_changes_the_fingerprint(self):
        plans = [_plan(goal_id=7)]

        saved = self._fingerprint(
            plans=plans, **_stored_goal(7, saved_previous_target=True)
        )

        assert saved != self._fingerprint(plans=plans, **_stored_goal(7))


# -- the adapter ---------------------------------------------------------------

AS_OF = datetime(2026, 12, 10, 15, 0, tzinfo=LOCAL_TIMEZONE)
TODAY_START = datetime(2026, 12, 10, 0, 0, tzinfo=LOCAL_TIMEZONE)


def _row(row_id: int, amount: str, plan_id: int | None, moment: str) -> dict:
    return {
        "id": row_id,
        "amount": amount,
        "fixed_expense_plan_id": plan_id,
        "transaction_date": moment,
    }


ROWS = [
    # Earlier in the window: spending, and a marked fixed expense.
    _row(1, "1000000.00", None, "2026-12-03T02:00:00+00:00"),
    _row(2, "1500000.00", 5, "2026-12-04T02:00:00+00:00"),
    # 16:59 UTC on 2026-12-09 is 23:59 that day in Vietnam: not today.
    _row(3, "40000.00", None, "2026-12-09T16:59:00+00:00"),
    # Today in Vietnam: spending, a fixed expense marked for this plan, and a
    # marker for another plan, which is ordinary spending of this one.
    _row(4, "120000.00", None, "2026-12-09T17:00:00+00:00"),
    _row(5, "500000.00", 5, "2026-12-10T01:00:00+00:00"),
    _row(6, "30000.00", 4, "2026-12-10T02:00:00Z"),
]


class TestTheSnapshotOfTheRows:
    def test_r_m_and_today_s_spending(self):
        snapshot = spending_snapshot(ROWS, _plan(), TODAY_START)

        # Total 3,190,000; M = 2,000,000 ≤ fixed 3,000,000, so E = 1,190,000.
        assert snapshot.marked_fixed == Decimal("2000000.00")
        assert snapshot.remaining_balance == Decimal("7810000.00")
        # 120,000 + 30,000; the 500,000 marked today is not spending.
        assert snapshot.today_spent == Decimal("150000.00")

    def test_m_above_the_fixed_expenses_is_capped_in_e_only(self):
        plan = _plan(fixed_expenses=Decimal("1000000"))

        snapshot = spending_snapshot(ROWS, plan, TODAY_START)

        assert snapshot.marked_fixed == Decimal("2000000.00")
        # E = 3,190,000 − min(2,000,000, 1,000,000).
        assert snapshot.remaining_balance == Decimal("6810000.00")


def _client(transactions: list[dict], requests: list[str] | None = None):
    """A client answering every read with ``transactions`` on one page."""

    def handle(request: httpx.Request) -> httpx.Response:
        table = request.url.path.rsplit("/", 1)[-1]
        if requests is not None:
            requests.append(table)
        if table == "daily_allocations":
            return httpx.Response(200, json=[{"day_index": 1}])
        page = [] if "or" in request.url.params else transactions
        headers = {}
        if "count=exact" in request.headers.get("prefer", ""):
            headers["content-range"] = f"0-{len(page) - 1}/{len(page)}"
        return httpx.Response(200, json=page, headers=headers)

    return create_client(
        "https://example.supabase.co",
        "sb_publishable_example",
        options=ClientOptions(
            httpx_client=httpx.Client(transport=httpx.MockTransport(handle))
        ),
    )


class TestTheAdapterReadsOnce:
    def test_one_read_of_the_window_gives_all_three(self):
        requests: list[str] = []
        source = SupabasePlanBalanceSource(
            _client(ROWS, requests), "owner", clock=lambda: AS_OF
        )

        snapshot = source.spending_snapshot(_plan())

        assert requests.count("transactions") == 1
        assert snapshot == spending_snapshot(ROWS, _plan(), TODAY_START)

    def test_r_agrees_with_the_remaining_balance(self):
        source = SupabasePlanBalanceSource(_client(ROWS), "owner", clock=lambda: AS_OF)

        snapshot = source.spending_snapshot(_plan())

        assert source.remaining_balance(_plan(), 10) == snapshot.remaining_balance

    def test_a_plan_without_rows_has_no_snapshot(self):
        source = SupabasePlanBalanceSource(_client([]), "owner", clock=lambda: AS_OF)

        assert source.spending_snapshot(_plan()) is not None
        empty = SupabasePlanBalanceSource(
            create_client(
                "https://example.supabase.co",
                "sb_publishable_example",
                options=ClientOptions(
                    httpx_client=httpx.Client(
                        transport=httpx.MockTransport(
                            lambda request: httpx.Response(200, json=[])
                        )
                    )
                ),
            ),
            "owner",
            clock=lambda: AS_OF,
        )
        assert empty.spending_snapshot(_plan()) is None


# -- the repository --------------------------------------------------------------


class _Rpc:
    def __init__(self, data=None, error=None) -> None:
        self.data, self.error = data, error

    def execute(self):
        if self.error is not None:
            raise self.error
        result = type("Result", (), {})()
        result.data = self.data
        return result


class _RpcClient:
    def __init__(self, rpc: _Rpc) -> None:
        self.rpc_query = rpc
        self.calls: list[tuple[str, dict]] = []

    def rpc(self, name, payload):
        self.calls.append((name, payload))
        return self.rpc_query


class TestTheRepository:
    def test_the_confirmation_sends_only_the_tap_and_returns_the_receipt(self):
        receipt = {"plan_id": 12, "savings_target": "1891891.90", "level": "CUT_NEEDS"}
        client = _RpcClient(_Rpc(data=receipt))
        key = UUID("00000000-0000-4000-8000-0000000000b2")

        result = SupabaseBudgetPlanRepository(client, "owner").confirm_goal_proposal(
            STORED_ID, "APPLY", 41, key
        )

        assert result == receipt
        assert client.calls == [
            (
                "confirm_goal_plan_proposal",
                {
                    "p_proposal_id": str(STORED_ID),
                    "p_option_id": "APPLY",
                    "p_confirmation_message_id": 41,
                    "p_idempotency_key": str(key),
                },
            )
        ]

    @pytest.mark.parametrize(
        ("code", "status", "message"),
        [
            ("PT409", 409, "Mục tiêu đã thay đổi, hãy xem lại."),
            ("22023", 422, "Đề xuất không có lựa chọn này."),
        ],
    )
    def test_a_refusal_keeps_the_database_s_sentence(self, code, status, message):
        client = _RpcClient(_Rpc(error=APIError({"code": code, "message": message})))
        repository = SupabaseBudgetPlanRepository(client, "owner")

        with pytest.raises(TransactionError) as caught:
            repository.confirm_goal_proposal(STORED_ID, "APPLY", 41, STORED_ID)

        assert (caught.value.status, caught.value.message) == (status, message)

    def test_a_stale_goal_proposal_keeps_the_database_s_sentence(self):
        message = "Mục tiêu đã thay đổi, hãy xem lại."
        client = _RpcClient(_Rpc(error=APIError({"code": "PT409", "message": message})))
        draft = ProposalDraft(
            kind="GOAL",
            plan_id=5,
            plan_version=2,
            source_revision=17,
            local_date=TODAY,
            amount=Decimal("1"),
            options=[],
            digest="a" * 64,
            floor_acknowledgement_required=False,
            idempotency_key=STORED_ID,
            request_fingerprint="b" * 64,
        )

        with pytest.raises(TransactionError) as caught:
            SupabaseBudgetPlanRepository(client, "owner").create_proposal(draft)

        assert (caught.value.status, caught.value.message) == (409, message)
