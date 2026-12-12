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

import app.api.v1.chat_proposals as chat_proposals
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
        #: The owner's wallets; another user's wallet is simply not here.
        self.owned_wallets = {
            7: {"id": 7, "name": "Tiền mặt", "is_archived": False},
            8: {"id": 8, "name": "Ví cũ", "is_archived": True},
            9: {"id": 9, "name": "Ngân hàng", "is_archived": False},
        }

    def wallet(self, account_id: int) -> dict | None:
        self.calls.append("wallet")
        return self.owned_wallets.get(account_id)

    def wallets(self) -> list[dict]:
        self.calls.append("wallets")
        return [
            {"id": item["id"], "name": item["name"]}
            for item in self.owned_wallets.values()
            if not item["is_archived"]
        ]

    def list_plans(self, active_only, limit, offset) -> dict:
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
    def create(self, data):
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


def _propose(service: BudgetPlanService, price: str, account_id: int | None = 7):
    return service.create_proposal(
        3,
        Decimal(price),
        source_revision=17,
        group_key="lifestyle",
        description="Tai nghe",
        account_id=account_id,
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

        payload = chat_proposals.proposal_payload(*_propose(service, "100000"))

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

    def test_the_apply_chip_answers_with_the_token_the_database_checks(self):
        service, _ = _service("4000000")

        payload = chat_proposals.proposal_payload(*_propose(service, "100000"))

        apply, cancel = payload["chips"]
        token = f"(mã đề xuất {payload['proposal_id']}/APPLY)"
        assert apply["answer"] == f"{apply['label']} {token}"
        # Postponing applies nothing, so its answer is no evidence.
        assert payload["proposal_id"] not in cancel["answer"]
        # The client renders the chips as one question and sends the answer.
        (question,) = payload["questions"]
        assert [option["answer"] for option in question["options"]] == [
            apply["answer"],
            cancel["answer"],
        ]

    def test_money_left_over_is_reported_as_unallocated(self):
        # A = 4,400,000 carries 800,000 a day for 5 days with 400,000 to spare.
        service, _ = _service("4500000")

        payload = chat_proposals.proposal_payload(*_propose(service, "100000"))

        assert payload["after"]["daily_allowance"] == "800000.00"
        assert payload["unallocated_amount"] == "400000.00"

    @pytest.mark.parametrize(
        ("price", "expensive"),
        [("560000", True), ("559999.99", False)],
        ids=["large", "just-below-large"],
    )
    def test_the_large_label_changes_nothing_the_user_can_do(self, price, expensive):
        # 10% x B_spendable = 560,000. A = 3,440,000 still covers the floor
        # over 5 days, so either price is a plain cut.
        service, repository = _service("4000000")

        payload = chat_proposals.proposal_payload(*_propose(service, price))

        assert payload["is_expensive"] is expensive
        assert payload["level"] == "SAFE"
        assert payload["infeasible_reason"] is None
        assert [chip["option_id"] for chip in payload["chips"]] == ["APPLY", "CANCEL"]
        assert repository.calls.count("create_proposal") == 1

    @pytest.mark.parametrize(
        ("remaining", "level", "chips", "shortfall"),
        [
            # On pace, R = n x D = 4,000,000: one cent more is below the floor.
            ("4000000", "CRITICAL_DANGER", ["APPLY_BELOW_FLOOR", "CANCEL"], "0.01"),
            # A = n x floor exactly is still on the floor.
            ("4000000.01", "SAFE", ["APPLY", "CANCEL"], "0"),
        ],
        ids=["one-cent-below", "on-the-floor"],
    )
    def test_a_floor_equal_to_the_allowance_warns_but_stays_feasible(
        self, remaining, level, chips, shortfall
    ):
        service, repository = _service(remaining)
        repository.plan = repository.plan.model_copy(
            update={"survival_floor": repository.plan.daily_allowance}
        )

        payload = chat_proposals.proposal_payload(*_propose(service, "0.01"))

        assert payload["level"] == level
        assert payload["infeasible_reason"] is None
        assert Decimal(payload["floor_shortfall"]) == Decimal(shortfall)
        assert [chip["option_id"] for chip in payload["chips"]] == chips
        assert repository.drafts[0].floor_acknowledgement_required is (
            level == "CRITICAL_DANGER"
        )

    def test_below_the_floor_the_apply_chip_has_its_own_id(self):
        # A = 500,000 < 1,000,000, the floor over 5 days: 500,000 short.
        service, repository = _service("1000000")

        payload = chat_proposals.proposal_payload(*_propose(service, "500000"))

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

        payload = chat_proposals.proposal_payload(*_propose(service, "200000"))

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

        payload = chat_proposals.proposal_payload(*_propose(service, "100000"))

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
                arguments={
                    "item_name": "Tai nghe",
                    "price": "100000",
                    "account_id": 7,
                },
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
            arguments={
                "item_name": "Tai nghe",
                "price": "100000",
                "account_id": 7,
            },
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


def _tools(monkeypatch, repository: _Repository):
    """The registry bound to one owner's fakes at 10:00 on 2026-11-05 in Vietnam."""
    import app.infrastructure.repositories.plan_balance as plan_balance

    monkeypatch.setattr(
        chat_tools, "SupabaseBudgetPlanRepository", lambda *a, **k: repository
    )
    monkeypatch.setattr(
        plan_balance,
        "SupabasePlanBalanceSource",
        lambda *a, **k: _Balance(Decimal("4000000"), repository.calls),
    )
    monkeypatch.setattr(
        chat_tools,
        "current_moment",
        lambda: datetime(2026, 11, 5, 3, 0, tzinfo=UTC),
        raising=False,
    )
    return chat_tools.build_tool_registry(client=None, user_id="u", places=Mock())


def _propose_call(**extra) -> ToolCall:
    return ToolCall(
        name="propose_rebalance",
        arguments={"item_name": "Tai nghe", "price": "100000", **extra},
    )


class TestTheSourceWalletOfAProposal:
    def test_the_draft_stores_the_chosen_wallet(self):
        service, repository = _service("4000000")

        _propose(service, "100000", account_id=9)

        assert repository.drafts[0].account_id == 9

    def test_without_a_wallet_the_review_is_answered_and_nothing_is_stored(self):
        service, repository = _service("4000000")

        review, stored = _propose(service, "100000", account_id=None)

        assert review.proposal is not None
        assert stored is None
        assert "create_proposal" not in repository.calls

    @pytest.mark.parametrize("account_id", [8, 99], ids=["archived", "not-owned"])
    def test_an_unusable_wallet_is_refused_before_any_read(self, account_id):
        service, repository = _service("4000000")

        with pytest.raises(TransactionError) as error:
            _propose(service, "100000", account_id=account_id)

        assert error.value.status == 422
        assert repository.calls == ["wallet"]
        assert repository.drafts == []


class TestTheToolOffersTheOwnersWallets:
    @pytest.mark.asyncio
    async def test_without_a_wallet_the_server_offers_wallet_chips(self, monkeypatch):
        repository = _Repository()
        tools = _tools(monkeypatch, repository)

        outcome = await tools.run(_propose_call())

        assert outcome.ok, outcome.error
        assert repository.drafts == []
        assert outcome.data["needs_account"] is True
        assert outcome.data["proposal_id"] is None
        assert outcome.data["chips"] == []
        # The figures of the review are still there for the reply.
        assert outcome.data["after"]["groups"] == {"lifestyle": "780000.00"}
        (question,) = outcome.data["questions"]
        assert question["multi_select"] is False
        assert [option["label"] for option in question["options"]] == [
            "Tiền mặt",
            "Ngân hàng",
        ]
        assert [option["answer"] for option in question["options"]] == [
            "Dùng ví Tiền mặt (mã ví 7)",
            "Dùng ví Ngân hàng (mã ví 9)",
        ]
        assert outcome.data["wallets"] == [
            {"account_id": 7, "name": "Tiền mặt"},
            {"account_id": 9, "name": "Ngân hàng"},
        ]

    @pytest.mark.asyncio
    async def test_more_wallets_than_chips_are_all_listed(self, monkeypatch):
        repository = _Repository()
        repository.owned_wallets = {
            index: {"id": index, "name": f"Ví {index}", "is_archived": False}
            for index in range(1, 8)
        }
        tools = _tools(monkeypatch, repository)

        outcome = await tools.run(_propose_call())

        (question,) = outcome.data["questions"]
        assert len(question["options"]) == 5
        assert [item["account_id"] for item in outcome.data["wallets"]] == list(
            range(1, 8)
        )

    @pytest.mark.asyncio
    async def test_an_owner_without_a_usable_wallet_gets_no_chip(self, monkeypatch):
        repository = _Repository()
        repository.owned_wallets = {8: {"id": 8, "name": "Ví cũ", "is_archived": True}}
        tools = _tools(monkeypatch, repository)

        outcome = await tools.run(_propose_call())

        assert outcome.data["needs_account"] is True
        assert outcome.data["questions"] == []
        assert outcome.data["wallets"] == []

    @pytest.mark.asyncio
    async def test_an_infeasible_purchase_asks_for_no_wallet(self, monkeypatch):
        repository = _Repository()
        tools = _tools(monkeypatch, repository)

        outcome = await tools.run(_propose_call(price="9000000"))

        assert outcome.ok, outcome.error
        assert outcome.data["infeasible_reason"]
        assert outcome.data["needs_account"] is False
        assert "wallets" not in repository.calls

    @pytest.mark.asyncio
    async def test_a_wallet_the_model_made_up_is_refused(self, monkeypatch):
        repository = _Repository()
        tools = _tools(monkeypatch, repository)

        outcome = await tools.run(_propose_call(account_id=99))

        assert not outcome.ok
        assert repository.drafts == []


class _ConfirmRepository(_Repository):
    """Records what the confirm tool sends to the confirming RPC."""

    def __init__(self) -> None:
        super().__init__()
        self.confirmations: list[tuple] = []

    def confirm_proposal(
        self, proposal_id, option_id, confirmation_message_id, idempotency_key
    ):
        from app.domain.budget_plan import RebalanceResult

        self.calls.append("confirm_proposal")
        self.confirmations.append(
            (proposal_id, option_id, confirmation_message_id, idempotency_key)
        )
        return RebalanceResult(
            plan_id=3,
            plan_version=5,
            rebalanced=True,
            before={},
            after={},
            daily_allowance_before=Decimal("800000"),
            daily_allowance_after=Decimal("780000"),
            survival_floor=Decimal("200000"),
        )


_STORED = "00000000-0000-4000-8000-000000000003"
_KEY = "00000000-0000-4000-8000-0000000000aa"


def _confirm_call(**extra) -> ToolCall:
    arguments = {
        "proposal_id": _STORED,
        "option_id": "APPLY",
        "confirmation_message_id": 41,
        "idempotency_key": _KEY,
        **extra,
    }
    return ToolCall(
        name="confirm_and_rebalance_budget",
        arguments={key: value for key, value in arguments.items() if value is not None},
    )


class TestTheChipsCarryTheTermsTheyApprove:
    """The caption above the apply chip is written by the server from the
    review, so a tap approves terms the user saw, whatever the model says."""

    @pytest.mark.asyncio
    async def test_the_caption_names_the_price_the_wallet_and_the_cut(
        self, monkeypatch
    ):
        tools = _tools(monkeypatch, _Repository())

        outcome = await tools.run(_propose_call(account_id=7))

        (question,) = outcome.data["questions"]
        caption = question["question"]
        assert "Tai nghe" in caption and "100.000đ" in caption
        assert "Tiền mặt" in caption
        assert "nhóm mua sắm, giải trí" in caption
        assert "800.000đ → 780.000đ" in caption and "5 ngày" in caption
        assert "sàn" not in caption

    def test_the_caption_shows_the_exact_price(self):
        service, _ = _service("4000000")

        payload = chat_proposals.proposal_payload(*_propose(service, "1500.5"))

        assert "1.500,50đ" in payload["questions"][0]["question"]

    def test_below_the_floor_the_caption_states_the_shortfall(self):
        service, _ = _service("1000000")

        payload = chat_proposals.proposal_payload(
            *_propose(service, "500000"), item_name="Tai nghe", wallet_name="Ví"
        )

        (question,) = payload["questions"]
        assert "dưới sàn sống, thiếu 500.000đ" in question["question"]
        assert len(question["question"]) <= 500

    def test_the_longest_names_and_amounts_still_fit_with_every_term(self):
        from types import SimpleNamespace

        from app.domain.chat import ChatQuestion

        largest = Decimal("9999999999999.99")
        review = SimpleNamespace(
            plan=SimpleNamespace(groups=[SimpleNamespace(daily_amount=largest)]),
            below_floor=True,
            floor_shortfall=largest,
            purchase_amount=largest,
            proposal=SimpleNamespace(daily_allowance_after=largest),
            remaining_days=365,
        )

        caption = chat_proposals.proposal_caption(
            review, "x" * 200, "y" * 300, "lifestyle"
        )

        assert "thiếu 9.999.999.999.999,99đ" in caption
        assert "9.999.999.999.999,99đ → 9.999.999.999.999,99đ" in caption
        assert caption.endswith("365 ngày còn lại. Bạn muốn làm gì với phương án này?")
        ChatQuestion(question=caption, options=())


class TestTheConfirmToolAppliesOnlyAStoredProposal:
    """The tool names a proposal and an option; the database recomputes and
    writes everything else (ADR 0015)."""

    @pytest.mark.asyncio
    async def test_only_the_proposal_and_the_tap_reach_the_rpc(self, monkeypatch):
        repository = _ConfirmRepository()
        tools = _tools(monkeypatch, repository)

        outcome = await tools.run(_confirm_call())

        assert outcome.ok, outcome.error
        assert repository.confirmations == [(UUID(_STORED), "APPLY", 41, UUID(_KEY))]
        # No plan, E, wallet or revision is read here: the RPC reads them.
        assert repository.calls == ["confirm_proposal"]
        assert outcome.data["rebalanced"] is True

    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        ("field", "value"),
        [
            ("purchase_amount", "100000"),
            ("allocations", [{"group_key": "food", "daily_amount": "1"}]),
            ("plan_id", 3),
            ("account_id", 7),
            ("group_key", "food"),
        ],
    )
    async def test_a_figure_from_the_model_is_refused(self, monkeypatch, field, value):
        repository = _ConfirmRepository()
        tools = _tools(monkeypatch, repository)

        outcome = await tools.run(_confirm_call(**{field: value}))

        assert outcome.error_code == "invalid_arguments"
        assert repository.calls == []

    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        "changes",
        [
            {"confirmation_message_id": None},
            {"idempotency_key": None},
            {"option_id": "CANCEL"},
            {"proposal_id": "not-a-proposal-id-but-36-characters!"},
        ],
        ids=["no-tap", "no-key", "cancel", "bad-id"],
    )
    async def test_without_a_tapped_apply_option_nothing_is_written(
        self, monkeypatch, changes
    ):
        repository = _ConfirmRepository()
        tools = _tools(monkeypatch, repository)

        outcome = await tools.run(_confirm_call(**changes))

        assert not outcome.ok
        assert repository.calls == []


class TestOnlyALiveProposalHasChips:
    @pytest.mark.parametrize("status", ["CANCELLED", "EXPIRED", "APPLIED"])
    def test_a_proposal_that_is_not_active_offers_nothing_to_apply(self, status):
        service, _ = _service("4000000")
        review, stored = _propose(service, "100000")

        payload = chat_proposals.proposal_payload(
            review, stored.model_copy(update={"status": status})
        )

        assert payload["proposal_status"] == status
        assert payload["chips"] == []
        assert payload["questions"] == []


class TestWalletChipsCanBeToldApart:
    def test_wallets_sharing_a_name_show_their_id(self):
        choice = chat_proposals.wallet_choice(
            [
                {"id": 7, "name": "Tiền mặt"},
                {"id": 8, "name": "Tiền mặt"},
                {"id": 9, "name": "Ngân hàng"},
            ]
        )

        (question,) = choice["questions"]
        assert [option["label"] for option in question["options"]] == [
            "Tiền mặt (mã ví 7)",
            "Tiền mặt (mã ví 8)",
            "Ngân hàng",
        ]

    def test_a_long_wallet_name_still_fits_a_chip(self):
        from app.domain.chat import ChatQuestionOption

        long_name = "Ví " + "a" * 300
        choice = chat_proposals.wallet_choice(
            [{"id": 7, "name": long_name}, {"id": 8, "name": long_name}]
        )

        options = choice["questions"][0]["options"]
        for option in options:
            assert len(option["label"]) <= 200
            ChatQuestionOption.model_validate(option)
        assert options[0]["label"].endswith("(mã ví 7)")
        assert options[0]["answer"] == f"Dùng ví {long_name} (mã ví 7)"

    def test_names_cut_to_the_same_label_show_their_id(self):
        prefix = "Ví " + "b" * 250
        choice = chat_proposals.wallet_choice(
            [{"id": 7, "name": prefix + " một"}, {"id": 8, "name": prefix + " hai"}]
        )

        labels = [option["label"] for option in choice["questions"][0]["options"]]
        assert len(set(labels)) == 2
        assert labels[0].endswith("(mã ví 7)") and labels[1].endswith("(mã ví 8)")


class TestTheDatabaseCutMatchesTheEngine:
    """The figures tests/backend-e2e/sql/confirm_budget_plan_proposal_test.sql
    expects from confirm_budget_plan_proposal, cut here by the engine: the
    README example on day 5 of 30 with groups food 60,000 / lifestyle 25,000
    / transport 15,000. If the engine changes, that SQL file must too."""

    @staticmethod
    def _cut(needs_limit: str):
        from app.domain.budget_plan import PlanTotals, propose_rebalance

        groups = tuple(
            PlanGroup(
                group_key=key,
                pillar=pillar,
                daily_amount=Decimal(amount),
                total_amount=Decimal(amount) * 30,
            )
            for key, pillar, amount in (
                ("food", "needs", "60000"),
                ("lifestyle", "wants", "25000"),
                ("transport", "needs", "15000"),
            )
        )
        capacity = {
            pillar: EnvelopeCapacity(pillar=pillar)
            for pillar in ("needs", "wants", "culture", "unexpected")
        }
        capacity["needs"].category_limit_total = Decimal(needs_limit)
        return propose_rebalance(
            totals=PlanTotals(
                spendable_budget=Decimal("3000000"),
                daily_allowance=Decimal("100000"),
                survival_floor=Decimal("10000"),
                groups=groups,
            ),
            duration_days=30,
            current_day=5,
            purchase_amount=Decimal("1500000"),
            remaining_budget=Decimal("2600000"),
            capacity=capacity,
        )

    def test_the_sql_fixture_is_the_engine_s_cut(self):
        proposal = self._cut("0")

        amounts = {
            item.group_key: str(item.daily_amount) for item in proposal.allocations
        }
        assert amounts == {
            "food": "33846.15",
            "lifestyle": "0.00",
            "transport": "8461.54",
        }
        assert str(proposal.daily_allowance_after) == "42307.69"
        assert str(proposal.unallocated_amount) == "0.06"
        assert len(proposal.warnings) == 1

    def test_the_sql_envelope_case_is_infeasible_for_the_engine(self):
        from app.domain.budget_plan import RebalanceInfeasible

        with pytest.raises(RebalanceInfeasible):
            self._cut("1800000")


class TestTheProposalDayIsTheVietnamDay:
    """The tool binds the proposal to the Vietnam day of its one moment.

    From 00:00 to 06:59 in Vietnam the UTC date is the day before, and the
    database refuses a proposal for any day but its own Vietnam day.
    """

    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        ("moment", "day"),
        [
            (datetime(2026, 11, 4, 16, 30, tzinfo=UTC), date(2026, 11, 4)),
            (datetime(2026, 11, 4, 16, 59, 59, tzinfo=UTC), date(2026, 11, 4)),
            (datetime(2026, 11, 4, 17, 0, tzinfo=UTC), date(2026, 11, 5)),
            (datetime(2026, 11, 4, 17, 30, tzinfo=UTC), date(2026, 11, 5)),
            (datetime(2026, 11, 4, 23, 59, 59, tzinfo=UTC), date(2026, 11, 5)),
        ],
        ids=["23:30", "23:59:59", "00:00", "00:30", "06:59:59"],
    )
    async def test_the_draft_carries_the_vietnam_day(self, monkeypatch, moment, day):
        repository = _Repository()
        tools = _tools(monkeypatch, repository)
        monkeypatch.setattr(chat_tools, "current_moment", lambda: moment)

        outcome = await tools.run(_propose_call(account_id=7))

        assert outcome.ok, outcome.error
        assert [draft.local_date for draft in repository.drafts] == [day]
