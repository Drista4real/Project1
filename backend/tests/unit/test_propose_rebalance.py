"""The propose_rebalance tool: one read of E, one proposal row, no finance write.

Plan 3 grants 5,600,000 over 7 days from 2026-11-03, so on 2026-11-05 it is
on day 3 and n = 5. Today's allocation is lifestyle 800,000 a day and the
survival floor is 200,000 a day, so the floor over n days is 1,000,000.
"""

from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from unittest.mock import Mock
from uuid import UUID, uuid4

import pytest

import app.api.v1.chat_tools as chat_tools
from app.application.budget_plan import BudgetPlanService
from app.application.chat_tools import TOOL_NAMES, WRITING_TOOLS
from app.domain.budget_plan import (
    OPEN_PLAN_STATUSES,
    BudgetPlan,
    EnvelopeCapacity,
    PlanGroup,
    ProposalDraft,
    StoredProposal,
)
from app.domain.chat import ToolCall
from app.domain.transactions import TransactionError

TODAY = date(2026, 11, 5)


def _plan() -> BudgetPlan:
    return BudgetPlan(
        id=3,
        title="Kế hoạch",
        status="ACTIVE",
        total_income=Decimal("8000000"),
        duration_days=7,
        savings_target=Decimal("1000000"),
        fixed_expenses=Decimal("1400000"),
        start_date=TODAY - timedelta(days=2),
        spendable_budget=Decimal("5600000"),
        daily_allowance=Decimal("800000"),
        survival_floor=Decimal("200000"),
        plan_version=4,
        config_version="budget-engine-v1",
        groups=(
            PlanGroup(
                group_key="lifestyle",
                pillar="wants",
                daily_amount=Decimal("800000"),
                total_amount=Decimal("5600000"),
            ),
        ),
    )


class _Repository:
    """One owner with one current plan; every call is recorded in order."""

    def __init__(self, capacity: dict[str, EnvelopeCapacity] | None = None) -> None:
        self.plan = _plan()
        self.capacity = capacity
        self.calls: list[str] = []
        self.drafts: list[ProposalDraft] = []

    def list_plans(self, active_only, limit, offset, today=None) -> dict:
        self.calls.append("list_plans")
        items = [self.plan] if self.plan.status in OPEN_PLAN_STATUSES else []
        return {"items": items, "total": len(items), "limit": limit, "offset": offset}

    def get(self, plan_id: int) -> BudgetPlan:
        self.calls.append("get")
        if plan_id != self.plan.id:
            raise TransactionError(404, "Budget plan not found")
        return self.plan

    def groups_on(self, plan_id: int, day: date):
        self.calls.append("groups_on")
        return self.plan.groups

    def envelope_capacity(self, month: date) -> dict[str, EnvelopeCapacity]:
        self.calls.append("envelope_capacity")
        return self.capacity or {
            pillar: EnvelopeCapacity(pillar=pillar)
            for pillar in ("needs", "wants", "culture", "unexpected")
        }

    def finance_revision(self) -> int:
        self.calls.append("finance_revision")
        return 17

    def create_proposal(self, draft: ProposalDraft) -> StoredProposal:
        self.calls.append("create_proposal")
        self.drafts.append(draft)
        return StoredProposal(
            id=UUID("00000000-0000-4000-8000-000000000003"),
            status="ACTIVE",
            expires_at=datetime(2026, 11, 5, 3, 10, tzinfo=UTC),
        )

    # The finance writes the tool must never reach.
    def rebalance(self, request):
        raise AssertionError("propose_rebalance must not rebalance")

    def create(self, plan, allocations):
        raise AssertionError("propose_rebalance must not create a plan")


class _Balance:
    def __init__(self, remaining: Decimal | None, calls: list[str]) -> None:
        self.remaining = remaining
        self.calls = calls

    def remaining_balance(self, plan: BudgetPlan, day_index: int) -> Decimal | None:
        self.calls.append(f"remaining_balance:{plan.id}:{day_index}")
        return self.remaining


def _service(remaining: str | None, capacity=None):
    repository = _Repository(capacity)
    balance = _Balance(
        None if remaining is None else Decimal(remaining), repository.calls
    )
    service = BudgetPlanService(repository, balance_source=balance, today=lambda: TODAY)
    return service, repository


def _propose(service: BudgetPlanService, price: str):
    return service.create_proposal(
        3,
        Decimal(price),
        source_revision=17,
        group_key="lifestyle",
        description="Tai nghe",
    )


class TestTheToolWritesOnlyOneProposal:
    def test_e_is_read_once_and_only_a_proposal_is_written(self):
        service, repository = _service("4000000")

        _propose(service, "100000")

        reads = [
            call for call in repository.calls if call.startswith("remaining_balance")
        ]
        assert reads == ["remaining_balance:3:3"]
        # The caller read the revision before; the service reads it once more
        # after every input, then stores the proposal.
        assert repository.calls.count("finance_revision") == 1
        assert repository.calls.index("finance_revision") > repository.calls.index(
            reads[0]
        )
        assert repository.calls[-1] == "create_proposal"
        assert repository.calls.count("create_proposal") == 1

    def test_the_draft_binds_version_revision_day_and_a_server_key(self):
        service, repository = _service("4000000")

        _propose(service, "100000")

        draft = repository.drafts[0]
        assert draft.kind == "PURCHASE"
        assert (draft.plan_id, draft.plan_version, draft.source_revision) == (3, 4, 17)
        assert draft.local_date == TODAY
        assert draft.amount == Decimal("100000")
        assert draft.algorithm_version == "rebalance-proposal-v1"
        assert isinstance(draft.idempotency_key, UUID)
        assert len(draft.digest) == 64 and len(draft.request_fingerprint) == 64

    def test_the_tool_is_registered_and_is_not_a_writing_tool(self):
        tools = chat_tools.build_tool_registry(client=None, user_id="u", places=Mock())

        assert "propose_rebalance" in TOOL_NAMES
        assert "propose_rebalance" in tools.names
        assert "propose_rebalance" not in WRITING_TOOLS
        assert tools.writes("propose_rebalance") is False


class TestTheResult:
    def test_a_cut_returns_before_after_and_two_stable_chips(self):
        # A = 3,900,000 < 800,000 x 5, so the day shrinks to 780,000.
        service, _ = _service("4000000")

        payload = chat_tools.proposal_payload(*_propose(service, "100000"))

        assert payload["level"] == "SAFE"
        assert payload["before"] == {
            "daily_allowance": "800000",
            "groups": {"lifestyle": "800000"},
        }
        assert payload["after"] == {
            "daily_allowance": "780000.00",
            "groups": {"lifestyle": "780000.00"},
        }
        assert payload["remaining_balance"] == "4000000"
        assert payload["remaining_days"] == 5
        assert payload["available_after_purchase"] == "3900000"
        assert payload["unallocated_amount"] == "0.00"
        assert payload["warnings"] == []
        assert payload["infeasible_reason"] is None
        assert payload["proposal_id"] == "00000000-0000-4000-8000-000000000003"
        assert payload["floor_acknowledgement_required"] is False
        assert [chip["option_id"] for chip in payload["chips"]] == ["APPLY", "CANCEL"]
        assert {chip["proposal_id"] for chip in payload["chips"]} == {
            payload["proposal_id"]
        }

    def test_money_left_over_is_reported_as_unallocated(self):
        # A = 4,400,000 carries 800,000 a day for 5 days with 400,000 to spare.
        service, _ = _service("4500000")

        payload = chat_tools.proposal_payload(*_propose(service, "100000"))

        assert payload["after"]["daily_allowance"] == "800000.00"
        assert payload["unallocated_amount"] == "400000.00"

    def test_below_the_floor_the_apply_chip_has_its_own_id(self):
        # A = 500,000 < 1,000,000, the floor over 5 days: 500,000 short.
        service, repository = _service("1000000")

        payload = chat_tools.proposal_payload(*_propose(service, "500000"))

        assert payload["level"] == "CRITICAL_DANGER"
        assert payload["floor_acknowledgement_required"] is True
        assert payload["floor_shortfall"] == "500000.00"
        assert [chip["option_id"] for chip in payload["chips"]] == [
            "APPLY_BELOW_FLOOR",
            "CANCEL",
        ]
        assert repository.drafts[0].floor_acknowledgement_required is True

    def test_a_purchase_above_r_is_infeasible_and_stores_nothing(self):
        service, repository = _service("100000")

        payload = chat_tools.proposal_payload(*_propose(service, "200000"))

        assert payload["level"] == "INFEASIBLE"
        assert (
            payload["infeasible_reason"]
            == "Khoản mua vượt số tiền còn lại của kế hoạch."
        )
        assert payload["available_after_purchase"] == "-100000"
        assert payload["after"] is None
        assert payload["proposal_id"] is None
        assert payload["chips"] == []
        assert "create_proposal" not in repository.calls

    def test_a_cut_below_the_category_limits_is_infeasible(self):
        # wants carries 790,000 a day of category limits; the cut needs 780,000.
        capacity = {
            pillar: EnvelopeCapacity(pillar=pillar)
            for pillar in ("needs", "culture", "unexpected")
        }
        capacity["wants"] = EnvelopeCapacity(
            pillar="wants", category_limit_total=Decimal("5530000")
        )
        service, repository = _service("4000000", capacity)

        payload = chat_tools.proposal_payload(*_propose(service, "100000"))

        assert payload["level"] == "INFEASIBLE"
        assert "hạn mức các danh mục" in payload["infeasible_reason"]
        assert payload["chips"] == []
        assert "create_proposal" not in repository.calls

    def test_an_unknown_balance_is_insufficient_data_and_stores_nothing(self):
        service, repository = _service(None)

        with pytest.raises(TransactionError) as caught:
            _propose(service, "100000")

        assert caught.value.code == "INSUFFICIENT_DATA"
        assert "create_proposal" not in repository.calls

    def test_the_same_request_gives_the_same_fingerprint_and_option_ids(self):
        first_service, first = _service("4000000")
        second_service, second = _service("4000000")

        _propose(first_service, "100000")
        _propose(second_service, "100000")

        a, b = first.drafts[0], second.drafts[0]
        assert a.request_fingerprint == b.request_fingerprint
        assert a.digest == b.digest
        assert [o["option_id"] for o in a.options] == [
            o["option_id"] for o in b.options
        ]
        # A new proposal always gets its own key.
        assert a.idempotency_key != b.idempotency_key

    def test_another_price_changes_the_fingerprint(self):
        first_service, first = _service("4000000")
        second_service, second = _service("4000000")

        _propose(first_service, "100000")
        _propose(second_service, "100001")

        assert (
            first.drafts[0].request_fingerprint != second.drafts[0].request_fingerprint
        )


class TestTheRegisteredTool:
    @pytest.mark.asyncio
    async def test_the_tool_answers_with_json_ready_money(self, monkeypatch):
        import app.infrastructure.repositories.plan_balance as plan_balance

        repository = _Repository()
        monkeypatch.setattr(
            chat_tools, "SupabaseBudgetPlanRepository", lambda *a, **k: repository
        )
        monkeypatch.setattr(
            plan_balance,
            "SupabasePlanBalanceSource",
            lambda *a, **k: _Balance(Decimal("4000000"), repository.calls),
        )
        # 03:00 UTC is 10:00 on 2026-11-05 in Vietnam, day 3 of plan 3.
        monkeypatch.setattr(
            chat_tools,
            "current_moment",
            lambda: datetime(2026, 11, 5, 3, 0, tzinfo=UTC),
            raising=False,
        )
        tools = chat_tools.build_tool_registry(client=None, user_id="u", places=Mock())

        outcome = await tools.run(
            ToolCall(
                name="propose_rebalance",
                arguments={"plan_id": 3, "item_name": "Tai nghe", "price": "100000"},
            )
        )

        assert outcome.ok, outcome.error
        assert outcome.data["proposal_id"] == "00000000-0000-4000-8000-000000000003"
        assert outcome.data["after"]["groups"] == {"lifestyle": "780000.00"}
        assert repository.drafts[0].description == "Tai nghe"

    @pytest.mark.asyncio
    async def test_a_model_supplied_allocation_or_key_is_refused(self):
        tools = chat_tools.build_tool_registry(client=None, user_id="u", places=Mock())

        outcome = await tools.run(
            ToolCall(
                name="propose_rebalance",
                arguments={
                    "plan_id": 3,
                    "item_name": "Tai nghe",
                    "price": "100000",
                    "allocations": [{"group_key": "lifestyle", "daily_amount": "1"}],
                    "idempotency_key": str(uuid4()),
                },
            )
        )

        assert not outcome.ok
        assert outcome.error_code == "invalid_arguments"


_STEPS = ("revision", "moment", "E", "rpc")

#: The steps of one proposal: the handler's revision read, the moment, E,
#: the service's revision read after its inputs, and the function.
_ORDER = ["revision", "moment", "E", "revision", "rpc"]

class _World:
    """One owner's ledger, in ticks of time.

    ``write_before`` names the step a concurrent expense commits just before,
    the first time that step runs. It raises the revision, as the triggers
    do. E holds every expense
    committed when it is read: it has no created_at bound, so how the
    database clock stamped the row does not matter (test_plan_balance runs
    the real adapter with two clocks).
    """

    def __init__(self, write_before: str | None) -> None:
        self.write_before = write_before
        self.revision = 5
        self.tick = 0
        #: The tick each committed expense landed at.
        self.expenses: list[int] = []
        self.steps: list[str] = []
        self.e_counted_the_write = False
        self.written = False

    def step(self, name: str) -> None:
        if name == self.write_before and not self.written:
            self.written = True
            self.tick += 1
            self.expenses.append(self.tick)
            self.revision += 1
        self.tick += 1
        self.steps.append(name)


class _WorldRepository(_Repository):
    def __init__(self, world: _World) -> None:
        super().__init__()
        self.world = world

    def finance_revision(self) -> int:
        self.world.step("revision")
        return self.world.revision

    def create_proposal(self, draft: ProposalDraft) -> StoredProposal:
        # The function compares the revision under a lock with the current one.
        self.world.step("rpc")
        if draft.source_revision != self.world.revision:
            raise TransactionError(409, "Dữ liệu tài chính đã thay đổi")
        return super().create_proposal(draft)


class _WorldBalance:
    """E over every expense committed so far."""

    def __init__(self, world: _World) -> None:
        self.world = world

    def remaining_balance(self, plan: BudgetPlan, day_index: int) -> Decimal:
        self.world.step("E")
        counted = list(self.world.expenses)
        self.world.e_counted_the_write = bool(counted)
        return Decimal("4000000") - Decimal("300000") * len(counted)


async def _run_in(world: _World, monkeypatch):
    import app.infrastructure.repositories.plan_balance as plan_balance

    repository = _WorldRepository(world)

    def moment():
        world.step("moment")
        return datetime(2026, 11, 5, 3, 0, tzinfo=UTC)

    def balance(client, user_id, clock=None):
        return _WorldBalance(world)

    monkeypatch.setattr(
        chat_tools, "SupabaseBudgetPlanRepository", lambda *a, **k: repository
    )
    monkeypatch.setattr(plan_balance, "SupabasePlanBalanceSource", balance)
    monkeypatch.setattr(chat_tools, "current_moment", moment, raising=False)
    tools = chat_tools.build_tool_registry(client=None, user_id="u", places=Mock())
    return await tools.run(
        ToolCall(
            name="propose_rebalance",
            arguments={"plan_id": 3, "item_name": "Tai nghe", "price": "100000"},
        )
    )


class TestTheRevisionIsReadBeforeTheMoment:
    @pytest.mark.asyncio
    async def test_the_revision_moment_e_and_rpc_run_in_that_order(self, monkeypatch):
        world = _World(write_before=None)

        outcome = await _run_in(world, monkeypatch)

        assert outcome.ok, outcome.error
        assert world.steps == _ORDER

    @pytest.mark.asyncio
    @pytest.mark.parametrize("write_before", _STEPS)
    async def test_a_concurrent_expense_is_in_e_or_the_proposal_is_refused(
        self, monkeypatch, write_before
    ):
        world = _World(write_before=write_before)

        outcome = await _run_in(world, monkeypatch)

        # Never a stored proposal whose revision matches while E missed the
        # expense: the write is either counted or refused with a conflict.
        assert outcome.ok is False or world.e_counted_the_write
        if not outcome.ok:
            assert "Dữ liệu tài chính đã thay đổi" in outcome.error
