"""The propose_goal_plan and confirm_goal_plan tools (ADR 0018).

The fakes are those of ``test_goal_plan_proposal``: the plan of 2026-12-01 to
2026-12-31, today 2026-12-10 at 10:00 in Vietnam, and ADR 0018's example
goal of 10,000,000.00 by 2027-03-31.
"""

import re
import uuid
from datetime import UTC, date, datetime
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from pydantic import ValidationError
from test_goal_plan_proposal import (
    GOALS,
    SNAPSHOT,
    STORED_ID,
    _engine,
    _plan,
    _Repository,
    _Spending,
)

import app.api.v1.chat_proposals as chat_proposals
import app.api.v1.chat_tools as chat_tools
from app.application.chat import ChatService
from app.application.chat_choices import with_confirmation
from app.application.chat_tools import (
    TOOL_NAMES,
    WRITING_TOOLS,
    ProposeGoalPlanArgs,
    _clean_schema,
    ratio_amount,
)
from app.domain.chat import (
    CHOICE_TOOLS,
    CONFIRM_TOOLS,
    BudgetSlots,
    ChatMessage,
    ChatQuestion,
    ChatSession,
    ToolCall,
)
from app.domain.goal_plan import REASON_MESSAGES, GoalPlanInputs, review_goal_plan
from app.domain.transactions import TransactionError

#: 03:00 UTC is 10:00 on 2026-12-10 in Vietnam.
MOMENT = datetime(2026, 12, 10, 3, 0, tzinfo=UTC)
PROPOSAL = str(STORED_ID)
KEY = "00000000-0000-4000-8000-0000000000aa"


class _ToolRepository(_Repository):
    """The proposal fakes, plus the confirming RPC."""

    def __init__(self, **kwargs) -> None:
        super().__init__(**kwargs)
        self.confirmations: list[tuple] = []
        self.receipt = {
            "plan_id": 12,
            "replaced_plan_id": 5,
            "savings_target": "1891891.90",
            "daily_allowance_after": "187052.77",
        }
        self.error: Exception | None = None

    def goals_in_progress(self) -> list[dict]:
        # No goal is listed, so a new goal named like one is not offered chips.
        return []

    def confirm_goal_proposal(self, proposal_id, option_id, message_id, key):
        self.calls.append("confirm_goal_proposal")
        if self.error is not None:
            raise self.error
        self.confirmations.append((proposal_id, option_id, message_id, key))
        return self.receipt


def _tools(monkeypatch, repository=None, snapshot=SNAPSHOT):
    """The real registry bound to the fakes at 10:00 on 2026-12-10."""
    import app.infrastructure.repositories.plan_balance as plan_balance

    repository = repository or _ToolRepository()
    monkeypatch.setattr(
        chat_tools, "SupabaseBudgetPlanRepository", lambda *a, **k: repository
    )
    monkeypatch.setattr(
        plan_balance,
        "SupabasePlanBalanceSource",
        lambda *a, **k: _Spending(snapshot, repository.calls),
    )
    monkeypatch.setattr(chat_tools, "current_moment", lambda: MOMENT)
    return chat_tools.build_tool_registry(client=None, user_id="u", places=Mock())


def _propose(**arguments) -> ToolCall:
    request = {
        "name": "Đà Lạt",
        "target_amount": "10000000",
        "target_date": "2027-03-31",
    }
    request.update(arguments)
    return ToolCall(
        name="propose_goal_plan",
        arguments={key: value for key, value in request.items() if value is not None},
    )


def _confirm(**arguments) -> ToolCall:
    request = {
        "proposal_id": PROPOSAL,
        "option_id": "APPLY",
        "confirmation_message_id": 41,
        "idempotency_key": KEY,
    }
    request.update(arguments)
    return ToolCall(
        name="confirm_goal_plan",
        arguments={key: value for key, value in request.items() if value is not None},
    )


class TestTheArguments:
    @pytest.mark.parametrize(
        "arguments",
        [
            {"name": "Đà Lạt", "target_amount": "10000000"},
            {"name": "Đà Lạt", "ratio": 0.5, "base_amount": "20000000"},
            {"goal_id": 7},
            {"goal_id": 7, "target_amount": "10000000"},
        ],
        ids=["typed", "ratio", "stored-goal", "stored-goal-with-amount"],
    )
    def test_one_amount_source_is_accepted(self, arguments):
        ProposeGoalPlanArgs.model_validate(arguments)

    @pytest.mark.parametrize(
        "arguments",
        [
            {"name": "Đà Lạt"},
            {
                "name": "Đà Lạt",
                "target_amount": "1",
                "ratio": 0.5,
                "base_amount": "2",
            },
            {"goal_id": 7, "target_amount": "1", "ratio": 0.5, "base_amount": "2"},
            {"name": "Đà Lạt", "ratio": 0.5},
            {"name": "Đà Lạt", "base_amount": "2"},
            {"target_amount": "1"},
            {"name": "   ", "target_amount": "1"},
            {"name": "Đà Lạt", "ratio": 0.001, "base_amount": "1"},
            {"name": "Đà Lạt", "ratio": 1.5, "base_amount": "1"},
        ],
        ids=[
            "no-amount",
            "both-new",
            "both-stored",
            "ratio-alone",
            "base-alone",
            "no-name",
            "blank-name",
            "zero-after-rounding",
            "ratio-above-one",
        ],
    )
    def test_anything_but_one_amount_source_is_refused(self, arguments):
        with pytest.raises(ValidationError):
            ProposeGoalPlanArgs.model_validate(arguments)

    def test_the_server_multiplies_the_ratio(self):
        arguments = ProposeGoalPlanArgs.model_validate(
            {"name": "Đà Lạt", "ratio": 0.3, "base_amount": "15000000.55"}
        )

        # 4,500,000.165 to the cent, half to even: the rounding of every
        # ratio option (ADR 0010).
        assert arguments.amount == Decimal("4500000.16")
        assert arguments.amount == ratio_amount(Decimal("15000000.55"), 0.3)

    @pytest.mark.parametrize("value", ["2027-03-31", "2028-02-29"])
    def test_a_date_is_a_yyyy_mm_dd_string(self, value):
        arguments = ProposeGoalPlanArgs.model_validate(
            {"goal_id": 7, "target_date": value}
        )

        assert arguments.target_date == value
        assert arguments.deadline == date.fromisoformat(value)

    @pytest.mark.parametrize(
        "value",
        [
            "31/03/2027",
            "2027/03/31",
            "2027-02-30",
            "20270331",
            "2027-3-31",
            "2027-03-31T00",
        ],
    )
    def test_another_date_shape_is_refused(self, value):
        with pytest.raises(ValidationError):
            ProposeGoalPlanArgs.model_validate({"goal_id": 7, "target_date": value})

    @pytest.mark.parametrize(
        "field", ["plan_id", "savings_target", "current_amount", "remaining_balance"]
    )
    def test_no_figure_of_the_plan_is_an_argument(self, field):
        with pytest.raises(ValidationError):
            ProposeGoalPlanArgs.model_validate({"goal_id": 7, field: 1})

    def test_the_schema_has_a_plain_string_date_for_gemini(self):
        from google.genai import types

        schema = _clean_schema(ProposeGoalPlanArgs.model_json_schema())

        assert schema["properties"]["target_date"]["type"] == "STRING"
        assert "format" not in schema["properties"]["target_date"]
        assert "plan_id" not in schema["properties"]
        tools = chat_tools.build_tool_registry(client=None, user_id="u", places=Mock())
        declarations = [
            item
            for item in tools.declarations()
            if item["name"] in {"propose_goal_plan", "confirm_goal_plan"}
        ]
        assert len(declarations) == 2
        types.Tool(function_declarations=declarations)


class TestTheTwoToolsAreWiredIntoTheChat:
    def test_both_are_registered_and_only_the_confirmation_writes(self):
        tools = chat_tools.build_tool_registry(client=None, user_id="u", places=Mock())

        assert {"propose_goal_plan", "confirm_goal_plan"} <= set(TOOL_NAMES)
        assert {"propose_goal_plan", "confirm_goal_plan"} <= set(tools.names)
        assert tools.writes("confirm_goal_plan") is True
        assert tools.writes("propose_goal_plan") is False
        assert "confirm_goal_plan" in WRITING_TOOLS
        assert "propose_goal_plan" not in WRITING_TOOLS

    def test_the_proposal_offers_chips_and_both_confirmations_are_bound(self):
        assert "propose_goal_plan" in CHOICE_TOOLS
        assert CONFIRM_TOOLS == {"confirm_and_rebalance_budget", "confirm_goal_plan"}

    def test_the_key_comes_from_the_proposal_and_the_tap_from_the_turn(self):
        call = ToolCall(
            name="confirm_goal_plan",
            arguments={
                "proposal_id": PROPOSAL,
                "option_id": "APPLY",
                "confirmation_message_id": 999,
                "idempotency_key": KEY,
            },
        )

        bound = with_confirmation(call, 55)

        assert bound.arguments["confirmation_message_id"] == 55
        assert bound.arguments["idempotency_key"] == str(
            uuid.uuid5(
                uuid.NAMESPACE_URL,
                f"kakeibo:chat:confirm_goal_plan:proposal:{PROPOSAL}",
            )
        )


# -- a chat turn through the real registry -------------------------------------


class _ChatRepository:
    def __init__(self) -> None:
        self.stored: list[ChatMessage] = []

    def session(self, session_id: int) -> ChatSession:
        return ChatSession(id=session_id, title="Mục tiêu", slots=BudgetSlots())

    def messages(self, session_id: int, limit: int) -> list[ChatMessage]:
        return list(self.stored)

    def append_message(
        self,
        session_id,
        sender,
        content,
        tool_name=None,
        tool_args=None,
        tool_result=None,
        model_name=None,
    ):
        message = ChatMessage(
            id=500 + len(self.stored),
            session_id=session_id,
            sender=sender,
            content=content,
            tool_name=tool_name,
            tool_args=tool_args,
            tool_result=tool_result,
        )
        self.stored.append(message)
        return message

    def save_slots(self, session_id, slots) -> None:
        pass


class _Model:
    """Calls one tool, then explains the result in its own words."""

    def __init__(self, call: ToolCall) -> None:
        self.call = call
        self.is_mock = False
        self.explained: list[str] = []

    async def complete(self, *, system_prompt, user_input, slots, tools, history):
        if tools:
            return "", (self.call,)
        self.explained.append(user_input)
        return "Đã xong.", ()


async def _turn(
    monkeypatch,
    call: ToolCall,
    repository=None,
    chat=None,
    user_input="Trả lời:\n1. Áp dụng",
):
    tools = _tools(monkeypatch, repository)
    chat = chat or _ChatRepository()
    service = ChatService(
        repository=chat, registry=tools, model=_Model(call), system_prompt="system"
    )
    turn = await service.run_turn(session_id=1, user_input=user_input)
    return turn, chat


class TestAChatTurn:
    @pytest.mark.asyncio
    async def test_the_proposal_turn_shows_the_server_s_caption_and_chips(
        self, monkeypatch
    ):
        # The deadline is the one the user typed: the server reads it (ADR 0018).
        turn, _ = await _turn(
            monkeypatch, _propose(), user_input="Đà Lạt 10 triệu, hạn 31/03/2027"
        )

        (question,) = turn.questions
        assert question.question.startswith(
            "Mục tiêu Đà Lạt 10.000.000đ trước 31/03/2027."
        )
        apply, cancel = question.options
        assert apply.answer == (
            f"Áp dụng kế hoạch từ ngày mai (mã đề xuất {PROPOSAL}/APPLY)"
        )
        assert cancel.answer == "Hoãn lại, chưa áp dụng"

    @pytest.mark.asyncio
    async def test_the_confirmation_is_bound_to_the_turn_and_the_proposal(
        self, monkeypatch
    ):
        repository = _ToolRepository()
        chat = _ChatRepository()
        model_call = _confirm(confirmation_message_id=999, idempotency_key=None)

        await _turn(monkeypatch, model_call, repository, chat)
        await _turn(monkeypatch, model_call, repository, chat)

        first, second = repository.confirmations
        users = [item.id for item in chat.stored if item.sender == "user"]
        # The tap is this turn's user message, whatever the model sent.
        assert (first[2], second[2]) == (users[0], users[1])
        # B2: one proposal, one key, so a repeated tap replays the receipt.
        assert (
            first[3]
            == second[3]
            == uuid.uuid5(
                uuid.NAMESPACE_URL,
                f"kakeibo:chat:confirm_goal_plan:proposal:{PROPOSAL}",
            )
        )

    @pytest.mark.asyncio
    async def test_the_receipt_is_what_the_model_explains(self, monkeypatch):
        repository = _ToolRepository()
        tools = _tools(monkeypatch, repository)
        model = _Model(_confirm())
        service = ChatService(
            repository=_ChatRepository(),
            registry=tools,
            model=model,
            system_prompt="system",
        )

        turn = await service.run_turn(session_id=1, user_input="Áp dụng")

        (outcome,) = turn.tool_calls
        assert outcome.data == repository.receipt
        assert "1891891.90" in model.explained[0]
        assert "Chỉ dùng con số có trong kết quả" in model.explained[0]


# -- the tool results ------------------------------------------------------------

_NUMBER = re.compile(r"^-?\d+(\.\d+)?$")


def _figures(value) -> set[str]:
    """Every amount written as a string anywhere in a result."""
    if isinstance(value, dict):
        return set().union(*(_figures(item) for item in value.values()), set())
    if isinstance(value, list | tuple):
        return set().union(*(_figures(item) for item in value), set())
    if isinstance(value, str) and _NUMBER.match(value):
        return {str(Decimal(value).normalize())}
    return set()


class TestTheProposalResult:
    @pytest.mark.asyncio
    async def test_every_figure_is_the_engine_s_or_read_by_the_server(
        self, monkeypatch
    ):
        tools = _tools(monkeypatch)
        # The user said 20 million and half of it: the model sends both
        # figures as the user gave them and never the product.
        outcome = await tools.run(
            _propose(target_amount=None, ratio=0.5, base_amount="20000000")
        )

        assert outcome.ok, outcome.error
        data = outcome.data
        expected = _engine()
        # The tool's numbers are exactly the engine's on the inputs read.
        assert data["review"] == expected.model_dump(mode="json")
        assert data["level"] == expected.level
        assert data["goal"]["target_amount"] == "10000000.00"
        # The tool trace holds the user's figures, never a computed one.
        assert outcome.arguments["base_amount"] == "20000000"
        assert outcome.arguments["ratio"] == 0.5
        assert "target_amount" not in {
            key for key, value in outcome.arguments.items() if value is not None
        }
        read_by_the_server = {
            "6000000.00",  # R
            "300000",  # today's daily allowance, the sum of today's groups
            "10000000.00",  # ratio × base_amount, multiplied by the server
            "0",  # a new goal's current amount
        }
        allowed = _figures(expected.model_dump(mode="json")) | _figures(
            sorted(read_by_the_server)
        )
        assert _figures(data) <= allowed

    @pytest.mark.asyncio
    async def test_the_daily_allowance_before_is_today_s_groups(self, monkeypatch):
        outcome = await _tools(monkeypatch).run(_propose())

        assert outcome.data["daily_allowance_before"] == "300000"
        assert outcome.data["remaining_balance"] == "6000000.00"
        assert outcome.data["proposal_id"] == PROPOSAL

    @pytest.mark.asyncio
    async def test_a_goal_that_cannot_be_planned_says_why_and_offers_nothing(
        self, monkeypatch
    ):
        repository = _ToolRepository()

        outcome = await _tools(monkeypatch, repository).run(
            _propose(target_date="2026-12-10")
        )

        assert outcome.ok
        assert outcome.data["level"] is None
        assert outcome.data["reason_code"] == "DEADLINE_NOT_AFTER_TODAY"
        assert outcome.data["reason"] == REASON_MESSAGES["DEADLINE_NOT_AFTER_TODAY"]
        assert outcome.data["chips"] == [] and outcome.data["questions"] == []
        assert outcome.data["proposal_id"] is None
        assert repository.drafts == []

    @pytest.mark.asyncio
    async def test_an_infeasible_goal_says_why_and_offers_nothing(self, monkeypatch):
        repository = _ToolRepository()

        outcome = await _tools(
            monkeypatch,
            repository,
            SNAPSHOT.model_copy(update={"remaining_balance": Decimal("1000")}),
        ).run(_propose())

        assert outcome.data["level"] == "INFEASIBLE"
        assert outcome.data["reason"] == REASON_MESSAGES["NO_SPENDABLE_MONEY"]
        assert outcome.data["chips"] == []
        assert repository.drafts == []

    @pytest.mark.asyncio
    async def test_a_refusal_reaches_the_model_as_the_service_s_sentence(
        self, monkeypatch
    ):
        later = _plan(id=6, start_date=date(2026, 12, 20), duration_days=12)
        repository = _ToolRepository(plans=[_plan(), later])

        outcome = await _tools(monkeypatch, repository).run(_propose())

        assert not outcome.ok
        assert outcome.error == "Đã có kế hoạch bắt đầu sau hôm nay."
        assert repository.drafts == []

    @pytest.mark.asyncio
    async def test_a_stored_goal_needs_only_its_id(self, monkeypatch):
        repository = _ToolRepository(plans=[_plan(goal_id=7)])

        outcome = await _tools(monkeypatch, repository).run(
            ToolCall(
                name="propose_goal_plan",
                arguments={"goal_id": 7, "saved_previous_target": True},
            )
        )

        assert outcome.ok, outcome.error
        assert outcome.data["goal"]["saved_amount"] == "500000"
        caption = outcome.data["questions"][0]["question"]
        assert "Ghi nhận đã để dành 500.000đ." in caption
        assert repository.drafts[0].goal_saved_amount == Decimal("500000")


class TestTheCaption:
    @pytest.mark.asyncio
    async def test_the_caption_states_the_goal_the_target_and_the_change(
        self, monkeypatch
    ):
        outcome = await _tools(
            monkeypatch, _ToolRepository(plans=[_plan(goal_id=8)])
        ).run(_propose())

        caption = outcome.data["questions"][0]["question"]
        review = _engine()
        assert "thay mục tiêu Laptop" in caption
        assert "Từ 11/12/2026, 21 ngày: để dành 1.891.891,90đ" in caption
        assert f"300.000đ → {chat_proposals._vnd(review.daily_allowance)}" in caption
        assert "sàn sống" not in caption
        assert caption.endswith("Bạn muốn làm gì với phương án này?")

    @pytest.mark.asyncio
    async def test_below_the_floor_the_shortfall_comes_first(self, monkeypatch):
        outcome = await _tools(
            monkeypatch,
            snapshot=SNAPSHOT.model_copy(update={"marked_fixed": Decimal("0")}),
        ).run(_propose(target_amount="20000000"))

        caption = outcome.data["questions"][0]["question"]
        assert outcome.data["floor_shortfall"] == "963783.73"
        assert caption.startswith("Phương án này dưới sàn sống, thiếu 963.783,73đ.")
        apply = outcome.data["questions"][0]["options"][0]
        assert apply["answer"].endswith(f"(mã đề xuất {PROPOSAL}/APPLY_BELOW_FLOOR)")

    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        ("plans", "snapshot", "call"),
        [
            (
                [_plan(goal_id=7)],
                SNAPSHOT,
                ToolCall(
                    name="propose_goal_plan",
                    arguments={"goal_id": 7, "saved_previous_target": True},
                ),
            ),
            (
                [_plan()],
                SNAPSHOT.model_copy(update={"marked_fixed": Decimal("0")}),
                _propose(target_amount="20000000"),
            ),
        ],
        ids=["stored-goal-with-x", "below-floor"],
    )
    async def test_every_term_of_the_caption_is_what_the_tap_applies(
        self, monkeypatch, plans, snapshot, call
    ):
        repository = _ToolRepository(plans=plans)

        outcome = await _tools(monkeypatch, repository, snapshot).run(call)

        caption = outcome.data["questions"][0]["question"]
        (draft,) = repository.drafts
        option = draft.options[0]
        stored = option["review"]
        vnd = chat_proposals._vnd
        start = date.fromisoformat(stored["start_date"])
        savings = Decimal(stored["savings_target"])
        # The tapped option and the proposal row hold one savings target.
        assert draft.amount == savings
        assert (
            f"{vnd(draft.goal_target_amount)} trước "
            f"{draft.goal_target_date:%d/%m/%Y}" in caption
        )
        assert (
            f"Từ {start:%d/%m/%Y}, {stored['duration_days']} ngày: để dành "
            f"{vnd(savings)}, hạn mức ngày " in caption
        )
        assert f"→ {vnd(Decimal(stored['daily_allowance']))}." in caption
        if draft.goal_saved_amount is not None:
            assert f"Ghi nhận đã để dành {vnd(draft.goal_saved_amount)}." in caption
        if stored["below_floor"]:
            assert option["option_id"] == "APPLY_BELOW_FLOOR"
            assert option["floor_acknowledgement_required"] is True
            shortfall = Decimal(stored["survival_floor"]) * stored[
                "duration_days"
            ] - Decimal(stored["spendable_budget"])
            assert caption.startswith(
                f"Phương án này dưới sàn sống, thiếu {vnd(shortfall)}."
            )
        else:
            assert "sàn sống" not in caption

    def test_the_longest_names_and_amounts_still_fit_with_every_term(self):
        largest = Decimal("9999999999999.99")
        preview = SimpleNamespace(
            floor_shortfall=largest,
            review=SimpleNamespace(
                below_floor=True,
                daily_allowance=largest,
                survival_floor=largest,
                start_date=date(2026, 12, 11),
                duration_days=365,
                savings_target=largest,
            ),
            goal=SimpleNamespace(
                name="x" * 500,
                target_amount=largest,
                target_date=date(2027, 12, 31),
                saved_amount=largest,
            ),
            replaced_goal_name="y" * 500,
            daily_allowance_before=largest,
        )

        caption = chat_proposals.goal_plan_caption(preview)

        # The shortfall, the target, X, the savings target, before and after.
        assert caption.count("9.999.999.999.999,99đ") == 6
        assert "365 ngày" in caption
        assert len(caption) <= 500
        ChatQuestion(question=caption, options=())


class TestTheConfirmTool:
    @pytest.mark.asyncio
    async def test_only_the_proposal_and_the_tap_reach_the_rpc(self, monkeypatch):
        repository = _ToolRepository()

        outcome = await _tools(monkeypatch, repository).run(_confirm())

        assert outcome.ok, outcome.error
        assert repository.confirmations == [(STORED_ID, "APPLY", 41, uuid.UUID(KEY))]
        # Nothing is read or computed here: the RPC reads and recomputes.
        assert repository.calls == ["confirm_goal_proposal"]
        assert outcome.data == repository.receipt

    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        ("field", "value"),
        [
            ("savings_target", "1891891.90"),
            ("goal_id", 7),
            ("plan_id", 5),
            ("target_amount", "10000000"),
            ("review", {}),
        ],
    )
    async def test_a_figure_from_the_model_is_refused(self, monkeypatch, field, value):
        repository = _ToolRepository()

        outcome = await _tools(monkeypatch, repository).run(_confirm(**{field: value}))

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
        repository = _ToolRepository()

        outcome = await _tools(monkeypatch, repository).run(_confirm(**changes))

        assert not outcome.ok
        assert repository.calls == []

    @pytest.mark.asyncio
    async def test_a_conflict_reaches_the_model_as_the_database_s_sentence(
        self, monkeypatch
    ):
        repository = _ToolRepository()
        repository.error = TransactionError(409, "Mục tiêu đã thay đổi, hãy xem lại.")

        outcome = await _tools(monkeypatch, repository).run(_confirm())

        assert not outcome.ok
        assert outcome.error == "Mục tiêu đã thay đổi, hãy xem lại."


def test_the_fixture_goal_is_the_adr_example():
    """Guards the fixture the figures above rely on."""
    assert GOALS[7]["target_amount"] == "10000000.00"
    assert review_goal_plan(
        GoalPlanInputs(
            today=date(2026, 12, 10),
            current_plan_last_day=date(2026, 12, 31),
            remaining_balance=Decimal("6000000"),
            today_allocation={
                "food": Decimal("150000"),
                "transport": Decimal("50000"),
                "lifestyle": Decimal("100000"),
            },
            today_spent=Decimal("120000"),
            fixed_expenses=Decimal("3000000"),
            marked_fixed=Decimal("2000000"),
            target_amount=Decimal("10000000"),
            current_amount=Decimal("0"),
            target_date=date(2027, 3, 31),
        )
    ).savings_target == Decimal("1891891.90")
