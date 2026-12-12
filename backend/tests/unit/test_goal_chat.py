"""How the chat asks for a goal and keeps what it collected (ADR 0018).

The model never writes a figure or a date the user did not give: the server
computes the deadline chips, reads the goals it offers and answers a goal
plan in its own words.
"""

from datetime import UTC, date, datetime
from decimal import Decimal
from unittest.mock import Mock

import pytest
from pydantic import ValidationError

import app.api.v1.chat_tools as chat_tools
from app.application.chat_tools import AskUserQuestionArgs, QuestionOptionArgs
from app.domain.chat import ToolCall, months_later
from app.domain.goal_plan import REASON_MESSAGES

#: 03:00 UTC is 10:00 on 2026-12-10 in Vietnam.
MOMENT = datetime(2026, 12, 10, 3, 0, tzinfo=UTC)


def _ask(*options: dict) -> ToolCall:
    return ToolCall(
        name="ask_user_question",
        arguments={
            "questions": [
                {"question": "Bạn muốn đạt mục tiêu khi nào?", "options": list(options)}
            ]
        },
    )


def _registry(monkeypatch, moment=MOMENT):
    monkeypatch.setattr(chat_tools, "current_moment", lambda: moment)
    return chat_tools.build_tool_registry(client=None, user_id="u", places=Mock())


# -- deadline chips --------------------------------------------------------------


class TestCalendarMonths:
    @pytest.mark.parametrize(
        ("day", "months", "expected"),
        [
            (date(2026, 12, 10), 3, date(2027, 3, 10)),
            (date(2026, 12, 10), 12, date(2027, 12, 10)),
            (date(2026, 8, 31), 6, date(2027, 2, 28)),
            (date(2027, 8, 31), 6, date(2028, 2, 29)),
            (date(2026, 11, 30), 3, date(2027, 2, 28)),
            (date(2026, 5, 31), 1, date(2026, 6, 30)),
            (date(2026, 1, 15), 24, date(2028, 1, 15)),
        ],
    )
    def test_a_month_on_is_the_same_day_or_that_month_s_last(
        self, day, months, expected
    ):
        assert months_later(day, months) == expected


class TestDeadlineChips:
    @pytest.mark.asyncio
    async def test_the_server_writes_the_date_of_each_chip(self, monkeypatch):
        outcome = await _registry(monkeypatch).run(
            _ask(
                {"label": "3 tháng", "months_ahead": 3},
                {"label": "6 tháng", "months_ahead": 6},
                {"label": "12 tháng", "months_ahead": 12},
            )
        )

        assert outcome.ok, outcome.error
        options = outcome.data["questions"][0]["options"]
        assert [option["label"] for option in options] == [
            "3 tháng (10/03/2027)",
            "6 tháng (10/06/2027)",
            "12 tháng (10/12/2027)",
        ]
        assert [option["answer"] for option in options] == [
            "Hạn 10/03/2027 (2027-03-10)",
            "Hạn 10/06/2027 (2027-06-10)",
            "Hạn 10/12/2027 (2027-12-10)",
        ]
        assert all(option["amount"] is None for option in options)

    @pytest.mark.asyncio
    async def test_today_is_the_vietnam_day_not_the_utc_one(self, monkeypatch):
        # 18:00 UTC on 31/12 is already 01:00 on 01/01 in Vietnam.
        late = datetime(2026, 12, 31, 18, 0, tzinfo=UTC)

        outcome = await _registry(monkeypatch, late).run(
            _ask({"label": "a", "months_ahead": 3}, {"label": "b", "months_ahead": 6})
        )

        options = outcome.data["questions"][0]["options"]
        assert options[0]["answer"] == "Hạn 01/04/2027 (2027-04-01)"
        assert options[1]["answer"] == "Hạn 01/07/2027 (2027-07-01)"

    @pytest.mark.asyncio
    async def test_a_date_the_model_wrote_on_the_label_is_replaced(self, monkeypatch):
        outcome = await _registry(monkeypatch).run(
            _ask(
                {"label": "3 tháng (01/01/2020)", "months_ahead": 3},
                {"label": "Chưa biết"},
            )
        )

        first, plain = outcome.data["questions"][0]["options"]
        assert first["label"] == "3 tháng (10/03/2027)"
        assert "2020" not in first["answer"]
        # An option without a deadline keeps its label, as before.
        assert plain["label"] == plain["answer"] == "Chưa biết"

    def test_a_deadline_is_not_an_amount_too(self):
        with pytest.raises(ValidationError):
            QuestionOptionArgs.model_validate(
                {
                    "label": "3 tháng",
                    "months_ahead": 3,
                    "ratio": 0.5,
                    "base_amount": "1",
                }
            )

    @pytest.mark.parametrize("months", [0, 61, -3])
    def test_a_deadline_is_one_to_sixty_months_on(self, months):
        with pytest.raises(ValidationError):
            QuestionOptionArgs.model_validate({"label": "x", "months_ahead": months})

    def test_the_declaration_offers_months_ahead_to_gemini(self):
        from google.genai import types

        tools = chat_tools.build_tool_registry(client=None, user_id="u", places=Mock())
        (ask,) = [
            item for item in tools.declarations() if item["name"] == "ask_user_question"
        ]
        questions = ask["parameters"]["properties"]["questions"]
        option = questions["items"]["properties"]["options"]["items"]["properties"]
        assert option["months_ahead"]["type"] == "INTEGER"
        types.Tool(function_declarations=[ask])
        AskUserQuestionArgs.model_validate(
            {
                "questions": [
                    {
                        "question": "q",
                        "options": [{"label": "a", "months_ahead": 3}, {"label": "b"}],
                    }
                ]
            }
        )


# -- goal slots -------------------------------------------------------------------


class _Model:
    """A scripted model: each turn's choice in order; its explanations apart.

    A turn that offers tools takes the next scripted reply; an explanation,
    asked without tools, is recorded and answered with a fixed sentence.
    """

    def __init__(self, replies) -> None:
        self.replies = list(replies)
        self.calls: list[dict] = []
        self.explained: list[str] = []
        self.is_mock = False

    async def complete(self, *, system_prompt, user_input, slots, tools, history):
        if not tools:
            self.explained.append(user_input)
            return "Đã xong.", ()
        self.calls.append({"user_input": user_input, "slots": slots})
        return self.replies.pop(0) if self.replies else ("Mình đã ghi nhận.", ())


def _chat(monkeypatch, replies, repository=None, chat=None):
    """A chat service on the real registry, bound to the goal plan fakes."""
    from test_chat import FakeRepository
    from test_goal_plan_tools import _tools

    from app.application.chat import ChatService

    chat = chat or FakeRepository()
    model = _Model(replies)
    service = ChatService(
        repository=chat,
        registry=_tools(monkeypatch, repository),
        model=model,
        system_prompt="system",
    )
    return service, chat, model


def _propose(**arguments) -> ToolCall:
    request = {
        "name": "Đi Huế",
        "target_amount": "10000000",
        "target_date": "2027-03-31",
    }
    request.update(arguments)
    return ToolCall(
        name="propose_goal_plan",
        arguments={key: value for key, value in request.items() if value is not None},
    )


def _goal(chat) -> dict | None:
    goal = chat.sessions[1].slots.goal
    return goal.model_dump(mode="json", exclude_none=True) if goal else None


class TestGoalSlots:
    @pytest.mark.asyncio
    async def test_a_typed_amount_is_kept_as_the_server_validated_it(self, monkeypatch):
        service, chat, _ = _chat(monkeypatch, [("", (_propose(),))])

        await service.run_turn(session_id=1, user_input="Đi Huế 10 triệu, 31/03/2027")

        assert _goal(chat) == {
            "name": "Đi Huế",
            "target_amount": "10000000",
            "target_date": "2027-03-31",
        }

    @pytest.mark.asyncio
    async def test_a_ratio_is_kept_as_its_two_figures_not_their_product(
        self, monkeypatch
    ):
        call = _propose(target_amount=None, ratio=0.5, base_amount="20000000")
        service, chat, _ = _chat(monkeypatch, [("", (call,))])

        await service.run_turn(
            session_id=1, user_input="một nửa của 20 triệu, hạn 31/03/2027"
        )

        assert _goal(chat) == {
            "name": "Đi Huế",
            "ratio": 0.5,
            "base_amount": "20000000",
            "target_date": "2027-03-31",
        }

    @pytest.mark.asyncio
    async def test_the_saved_flag_is_never_a_slot(self, monkeypatch):
        from test_goal_plan_proposal import _plan
        from test_goal_plan_tools import _ToolRepository

        call = ToolCall(
            name="propose_goal_plan",
            arguments={"goal_id": 7, "saved_previous_target": True},
        )
        repository = _ToolRepository(plans=[_plan(goal_id=7)])
        service, chat, _ = _chat(monkeypatch, [("", (call,))], repository)

        await service.run_turn(session_id=1, user_input="Tiếp tục")

        assert "saved_previous_target" not in (_goal(chat) or {})

    @pytest.mark.asyncio
    async def test_a_deadline_the_engine_refused_is_asked_again(self, monkeypatch):
        service, chat, _ = _chat(
            monkeypatch, [("", (_propose(target_date="2026-12-10"),))]
        )

        turn = await service.run_turn(session_id=1, user_input="hạn 10/12/2026")

        assert turn.tool_calls[0].data["reason_code"] == "DEADLINE_NOT_AFTER_TODAY"
        assert _goal(chat) == {"name": "Đi Huế", "target_amount": "10000000"}

    @pytest.mark.asyncio
    async def test_without_a_current_plan_the_goal_is_kept_for_later(self, monkeypatch):
        from test_goal_plan_tools import _ToolRepository

        service, chat, _ = _chat(
            monkeypatch, [("", (_propose(),))], _ToolRepository(plans=[])
        )

        turn = await service.run_turn(session_id=1, user_input="Đi Huế")

        assert not turn.tool_calls[0].ok
        assert "lập kế hoạch chi tiêu trước" in turn.reply
        assert _goal(chat)["name"] == "Đi Huế"

    @pytest.mark.asyncio
    async def test_asking_which_goal_without_a_plan_keeps_the_goal(self, monkeypatch):
        from test_goal_plan_tools import _ToolRepository

        service, chat, _ = _chat(
            monkeypatch,
            [("", (_propose(),)), ("", (_ask_goal(),))],
            _ToolRepository(plans=[]),
        )
        await service.run_turn(session_id=1, user_input="Đi Huế")

        turn = await service.run_turn(session_id=1, user_input="Lập cho mình đi")

        assert not turn.tool_calls[0].ok
        assert _goal(chat)["name"] == "Đi Huế"

    @pytest.mark.asyncio
    async def test_a_confirmed_goal_plan_ends_the_goal(self, monkeypatch):
        from test_goal_plan_tools import _confirm

        service, chat, _ = _chat(
            monkeypatch, [("", (_propose(),)), ("", (_confirm(),))]
        )
        await service.run_turn(session_id=1, user_input="Đi Huế")

        await service.run_turn(session_id=1, user_input="Áp dụng")

        assert chat.sessions[1].slots.goal is None

    @pytest.mark.asyncio
    async def test_a_refused_confirmation_keeps_the_goal(self, monkeypatch):
        from test_goal_plan_tools import _confirm, _ToolRepository

        from app.domain.transactions import TransactionError

        repository = _ToolRepository()
        repository.error = TransactionError(409, "Kế hoạch đã thay đổi.")
        service, chat, _ = _chat(
            monkeypatch, [("", (_propose(),)), ("", (_confirm(),))], repository
        )
        await service.run_turn(session_id=1, user_input="Đi Huế")

        await service.run_turn(session_id=1, user_input="Áp dụng")

        assert _goal(chat)["name"] == "Đi Huế"

    @pytest.mark.asyncio
    async def test_tapping_hoan_lai_drops_the_goal_and_writes_nothing(
        self, monkeypatch
    ):
        from test_goal_plan_tools import _ToolRepository

        repository = _ToolRepository()
        # The model answers the tap in words: postponing calls no tool.
        service, chat, _ = _chat(
            monkeypatch,
            [("", (_propose(),)), ("Được, mình chưa áp dụng.", ())],
            repository,
        )
        await service.run_turn(
            session_id=1, user_input="Đi Huế 10 triệu, hạn 31/03/2027"
        )
        cancel = service_cancel_answer(chat)

        await service.run_turn(session_id=1, user_input=f"Trả lời:\n1. {cancel}")

        assert chat.sessions[1].slots.goal is None
        assert repository.confirmations == []

    @pytest.mark.asyncio
    async def test_another_answer_keeps_the_goal(self, monkeypatch):
        service, chat, _ = _chat(
            monkeypatch, [("", (_propose(),)), ("Bạn cần gì thêm?", ())]
        )
        await service.run_turn(session_id=1, user_input="Đi Huế")

        await service.run_turn(session_id=1, user_input="Cho mình nghĩ thêm")

        assert _goal(chat)["name"] == "Đi Huế"

    @pytest.mark.asyncio
    async def test_after_a_restart_the_model_reads_the_goal_again(self, monkeypatch):
        from app.application.chat import ChatService

        service, chat, _ = _chat(monkeypatch, [("", (_propose(),))])
        await service.run_turn(session_id=1, user_input="Đi Huế")

        # A new process: a new service and model over the stored session.
        model = _Model([("Bạn muốn áp dụng không?", ())])
        restarted = ChatService(
            repository=chat,
            registry=service.registry,
            model=model,
            system_prompt="system",
        )
        await restarted.run_turn(session_id=1, user_input="Tiếp tục nhé")

        assert model.calls[0]["slots"].goal.name == "Đi Huế"
        assert _goal(chat)["name"] == "Đi Huế"

    @pytest.mark.asyncio
    async def test_a_plan_s_inputs_never_touch_the_goal(self, monkeypatch):
        from test_chat import FakeRepository

        from app.domain.chat import BudgetSlots, ChatSession, GoalSlots

        chat = FakeRepository()
        chat.sessions[1] = ChatSession(
            id=1,
            title="t",
            slots=BudgetSlots(goal=GoalSlots(name="Đi Huế")),
        )
        create = ToolCall(
            name="create_budget_plan",
            arguments={"total_income": "8000000", "duration_days": 30},
        )
        service, chat, _ = _chat(monkeypatch, [("", (create,))], chat=chat)
        monkeypatch.setattr(
            service.registry, "run", _ok("create_budget_plan", {"plan_id": 1})
        )

        await service.run_turn(session_id=1, user_input="lập kế hoạch")

        assert _goal(chat) == {"name": "Đi Huế"}


def service_cancel_answer(chat) -> str:
    """The answer of the "Hoãn lại" chip the server stored with its offer."""
    (offer,) = [
        item for item in chat.stored_messages if item.tool_name == "propose_goal_plan"
    ]
    (cancel,) = [
        chip for chip in offer.tool_result["chips"] if chip["action"] == "CANCEL"
    ]
    return cancel["answer"]


def _ok(name: str, data: dict):
    from app.domain.chat import ToolOutcome

    async def run(call):
        return ToolOutcome(name=name, ok=True, data=data, arguments=call.arguments)

    return run


class TestStoredSlotsAreReadKeyByKey:
    def test_a_broken_goal_keeps_the_plan_s_inputs(self):
        from app.infrastructure.repositories.chat import _slots_from_record

        slots = _slots_from_record(
            {
                "budget_slots": {
                    "total_income": "8000000",
                    "duration_days": 30,
                    "goal": {"name": "", "target_amount": "-1"},
                }
            }
        )

        assert slots.total_income == 8000000
        assert slots.duration_days == 30
        assert slots.goal is None

    def test_an_unknown_or_broken_key_drops_only_itself(self):
        from app.infrastructure.repositories.chat import _slots_from_record

        slots = _slots_from_record(
            {
                "budget_slots": {
                    "savings_target": "2000000",
                    "duration_days": 0,
                    "surprise": 1,
                    "goal": {"name": "Đi Huế", "target_date": "2027-03-31"},
                }
            }
        )

        assert slots.savings_target == 2000000
        assert slots.duration_days is None
        assert slots.goal.name == "Đi Huế"
        assert slots.goal.target_date == date(2027, 3, 31)

    def test_a_readable_payload_is_read_whole(self):
        from app.infrastructure.repositories.chat import _slots_from_record

        payload = {"total_income": "8000000", "goal": {"goal_id": 7}}

        assert _slots_from_record({"budget_slots": payload}).to_payload() == {
            "total_income": "8000000",
            "goal": {"goal_id": 7},
        }

    def test_the_model_sees_the_goal_in_the_slot_region(self):
        from app.domain.chat import BudgetSlots, GoalSlots
        from app.infrastructure.ai.chat.gemini_chat import build_prompt

        prompt = build_prompt(
            user_input="tiếp",
            slots=BudgetSlots(goal=GoalSlots(name="Đi Huế")),
            history=(),
        )

        assert '"goal": {"name": "Đi Huế"}' in prompt


# -- a goal plan in the server's words -------------------------------------------


class TestAGoalPlanInTheServersWords:
    @pytest.mark.asyncio
    @pytest.mark.parametrize("code", sorted(REASON_MESSAGES))
    async def test_every_reason_is_said_word_for_word(self, monkeypatch, code):
        service, _, model = _chat(
            monkeypatch, [("Bạn cần để dành 99.999.999đ mỗi ngày.", (_propose(),))]
        )
        monkeypatch.setattr(
            service.registry,
            "run",
            _ok(
                "propose_goal_plan",
                {
                    "level": "INFEASIBLE" if code in _INFEASIBLE else None,
                    "reason_code": code,
                    "reason": REASON_MESSAGES[code],
                    "chips": [],
                    "questions": [],
                },
            ),
        )

        turn = await service.run_turn(session_id=1, user_input="Đi Huế")

        assert turn.reply == REASON_MESSAGES[code]
        assert model.explained == []

    @pytest.mark.asyncio
    async def test_a_past_deadline_is_refused_in_the_engine_s_sentence(
        self, monkeypatch
    ):
        service, _, model = _chat(
            monkeypatch, [("", (_propose(target_date="2026-12-09"),))]
        )

        turn = await service.run_turn(session_id=1, user_input="hạn 09/12/2026")

        assert turn.reply == REASON_MESSAGES["DEADLINE_NOT_AFTER_TODAY"]
        assert turn.questions == ()
        assert model.explained == []

    @pytest.mark.asyncio
    async def test_a_proposal_is_introduced_without_any_figure(self, monkeypatch):
        service, _, model = _chat(
            monkeypatch, [("Bạn cần 99.999.999đ, hạn mức 1đ/ngày.", (_propose(),))]
        )

        turn = await service.run_turn(
            session_id=1, user_input="Đi Huế 10 triệu, hạn 31/03/2027"
        )

        assert not any(character.isdigit() for character in turn.reply)
        assert model.explained == []
        (question,) = turn.questions
        assert question.question.startswith("Mục tiêu Đi Huế 10.000.000đ")
        assert "99.999.999" not in question.question

    @pytest.mark.asyncio
    async def test_the_receipt_of_a_confirmation_is_still_explained(self, monkeypatch):
        from test_goal_plan_tools import _confirm

        service, _, model = _chat(monkeypatch, [("", (_confirm(),))])

        await service.run_turn(session_id=1, user_input="Áp dụng")

        assert len(model.explained) == 1


#: The reasons of an infeasible goal plan; the others make it not applicable.
_INFEASIBLE = {"NO_SPENDABLE_MONEY", "BELOW_CATEGORY_LIMITS", "TOO_SMALL_TO_SPLIT"}


# -- goal chips --------------------------------------------------------------------


def _goals_repository(goals=None, **kwargs):
    """The goal plan fakes, listing the owner's goals in progress."""
    from test_goal_plan_proposal import GOALS
    from test_goal_plan_tools import _ToolRepository

    class _GoalsRepository(_ToolRepository):
        def goals_in_progress(self) -> list[dict]:
            self.calls.append("goals_in_progress")
            return [{"id": goal["id"], "name": goal["name"]} for goal in self.listed]

    repository = _GoalsRepository(**kwargs)
    # The newest first, as the repository orders them.
    repository.listed = goals if goals is not None else [GOALS[8], GOALS[7]]
    return repository


def _ask_goal(**arguments) -> ToolCall:
    return ToolCall(name="propose_goal_plan", arguments=arguments)


async def _offer(monkeypatch, repository, replies=()):
    """Turn one: the model asks the tool which goal; the server offers chips."""
    service, chat, model = _chat(
        monkeypatch,
        [("Bạn có 3 mục tiêu, tổng 99 triệu.", (_ask_goal(),)), *replies],
        repository,
    )
    turn = await service.run_turn(session_id=1, user_input="Mình muốn đặt mục tiêu")
    return service, chat, model, turn


def _answer_of(turn, label_start: str) -> str:
    (question,) = turn.questions
    (option,) = [
        item for item in question.options if item.label.startswith(label_start)
    ]
    return option.answer


class TestTheGoalChips:
    @pytest.mark.asyncio
    async def test_a_call_without_a_goal_offers_the_goals_in_progress(
        self, monkeypatch
    ):
        from app.application.chat import GOAL_CHOICE_INTRO

        repository = _goals_repository()
        _, _, model, turn = await _offer(monkeypatch, repository)

        (question,) = turn.questions
        assert question.question == "Bạn muốn lập kế hoạch cho mục tiêu nào?"
        assert [item.label for item in question.options] == [
            "Dùng mục tiêu Laptop",
            "Dùng mục tiêu Đà Lạt",
            "Tạo mục tiêu mới",
        ]
        assert question.options[1].answer == "Dùng mục tiêu Đà Lạt (mã mục tiêu 7)"
        # The server's words, not the model's figures; nothing is stored.
        assert turn.reply == GOAL_CHOICE_INTRO
        assert model.explained == []
        assert repository.drafts == []

    @pytest.mark.asyncio
    async def test_without_a_current_plan_no_goal_is_offered(self, monkeypatch):
        repository = _goals_repository(plans=[])
        _, chat, _, turn = await _offer(monkeypatch, repository)

        (outcome,) = turn.tool_calls
        assert not outcome.ok
        assert "lập kế hoạch chi tiêu trước" in outcome.error
        assert turn.questions == ()
        assert "goals_in_progress" not in repository.calls

    @pytest.mark.asyncio
    async def test_at_most_four_goals_are_offered_the_newest_first(self, monkeypatch):
        goals = [
            {"id": index, "name": f"Mục tiêu {index}"} for index in range(20, 14, -1)
        ]
        _, _, _, turn = await _offer(monkeypatch, _goals_repository(goals))

        labels = [item.label for item in turn.questions[0].options]
        assert labels == [
            "Dùng mục tiêu Mục tiêu 20",
            "Dùng mục tiêu Mục tiêu 19",
            "Dùng mục tiêu Mục tiêu 18",
            "Dùng mục tiêu Mục tiêu 17",
            "Tạo mục tiêu mới",
        ]

    @pytest.mark.asyncio
    async def test_without_a_goal_in_progress_the_new_goal_is_asked_for(
        self, monkeypatch
    ):
        from app.application.chat import GOAL_DETAILS_QUESTION

        _, _, _, turn = await _offer(monkeypatch, _goals_repository([]))

        assert turn.reply == GOAL_DETAILS_QUESTION
        assert turn.questions == ()

    @pytest.mark.asyncio
    async def test_goals_of_one_name_are_told_apart_by_their_id(self, monkeypatch):
        goals = [{"id": 31, "name": "Xe"}, {"id": 30, "name": " xe "}]
        _, _, _, turn = await _offer(monkeypatch, _goals_repository(goals))

        labels = [item.label for item in turn.questions[0].options]
        assert labels[:2] == [
            "Dùng mục tiêu Xe (mã mục tiêu 31)",
            "Dùng mục tiêu  xe  (mã mục tiêu 30)",
        ]


class TestTheSavedAmountIsTheServersChip:
    @pytest.mark.asyncio
    async def test_the_goal_the_plan_names_offers_both_answers_with_x(
        self, monkeypatch
    ):
        from test_goal_plan_proposal import _plan

        repository = _goals_repository(plans=[_plan(goal_id=7)])
        _, _, _, turn = await _offer(monkeypatch, repository)

        labels = [item.label for item in turn.questions[0].options]
        # The active goal first; X is the plan's savings target, read by the server.
        assert labels == [
            "Tiếp tục Đà Lạt, đã để dành 500.000đ",
            "Tiếp tục Đà Lạt, chưa để dành",
            "Dùng mục tiêu Laptop",
            "Tạo mục tiêu mới",
        ]

    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        "plan",
        [{"goal_id": 8}, {"goal_id": 7, "savings_target": 0}, {"goal_id": None}],
        ids=["another-goal", "nothing-set-aside", "no-goal"],
    )
    async def test_x_is_offered_only_for_the_plan_s_goal_with_savings(
        self, monkeypatch, plan
    ):
        from test_goal_plan_proposal import _plan

        if "savings_target" in plan:
            plan = {**plan, "savings_target": Decimal(plan["savings_target"])}
        repository = _goals_repository(
            [{"id": 7, "name": "Đà Lạt"}], plans=[_plan(**plan)]
        )
        _, _, _, turn = await _offer(monkeypatch, repository)

        labels = [item.label for item in turn.questions[0].options]
        assert labels == ["Dùng mục tiêu Đà Lạt", "Tạo mục tiêu mới"]

    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        ("label", "model_says", "expected"),
        [
            ("Tiếp tục Đà Lạt, đã", False, Decimal("500000")),
            ("Tiếp tục Đà Lạt, chưa", True, None),
        ],
        ids=["saved", "not-saved"],
    )
    async def test_the_saved_flag_is_the_tap_not_the_model(
        self, monkeypatch, label, model_says, expected
    ):
        from test_goal_plan_proposal import _plan

        repository = _goals_repository(plans=[_plan(goal_id=7)])
        # The model names another goal and the opposite answer: both dropped.
        call = _ask_goal(goal_id=8, saved_previous_target=model_says)
        service, chat, _, turn = await _offer(monkeypatch, repository, [("", (call,))])

        await service.run_turn(
            session_id=1, user_input=f"Trả lời:\n1. {_answer_of(turn, label)}"
        )

        (draft,) = repository.drafts
        assert draft.goal_id == 7
        assert draft.goal_saved_amount == expected


class TestThePickIsTheUsers:
    @pytest.mark.asyncio
    async def test_a_goal_id_the_model_sent_without_a_tap_is_dropped(self, monkeypatch):
        repository = _goals_repository()
        service, _, _ = _chat(monkeypatch, [("", (_ask_goal(goal_id=7),))], repository)

        turn = await service.run_turn(session_id=1, user_input="mục tiêu số 7")

        assert repository.drafts == []
        assert turn.tool_calls[0].arguments["goal_id"] is None
        assert turn.questions[0].question == "Bạn muốn lập kế hoạch cho mục tiêu nào?"

    @pytest.mark.asyncio
    async def test_a_tap_on_a_goal_proposes_that_goal(self, monkeypatch):
        repository = _goals_repository()
        service, _, _, turn = await _offer(
            monkeypatch, repository, [("", (_ask_goal(),))]
        )

        await service.run_turn(
            session_id=1,
            user_input=f"Trả lời:\n1. {_answer_of(turn, 'Dùng mục tiêu Đà')}",
        )

        (draft,) = repository.drafts
        assert draft.goal_id == 7
        assert draft.goal_saved_amount is None

    @pytest.mark.asyncio
    async def test_a_pick_from_an_older_offer_is_not_a_pick(self, monkeypatch):
        from test_goal_plan_proposal import GOALS

        repository = _goals_repository()
        service, _, _, first = await _offer(
            monkeypatch, repository, [("", (_ask_goal(),)), ("", (_ask_goal(),))]
        )
        laptop = _answer_of(first, "Dùng mục tiêu Laptop")
        # Laptop is no longer in progress when the server offers again.
        repository.listed = [GOALS[7]]
        await service.run_turn(session_id=1, user_input="Cho mình xem lại")

        turn = await service.run_turn(session_id=1, user_input=f"Trả lời:\n1. {laptop}")

        assert repository.drafts == []
        assert turn.tool_calls[0].arguments["goal_id"] is None

    @pytest.mark.asyncio
    async def test_tao_muc_tieu_moi_is_remembered_and_not_offered_again(
        self, monkeypatch
    ):
        repository = _goals_repository()
        # The new goal is named like a goal in progress: once the user chose
        # a new goal, no chip comes back for it.
        new_goal = _propose(name="Đà Lạt")
        service, _, _, turn = await _offer(
            monkeypatch,
            repository,
            [("Mục tiêu mới tên gì, cần bao nhiêu?", ()), ("", (new_goal,))],
        )
        await service.run_turn(
            session_id=1,
            user_input=f"Trả lời:\n1. {_answer_of(turn, 'Tạo mục tiêu mới')}",
        )

        last = await service.run_turn(
            session_id=1, user_input="Đà Lạt, 10 triệu, hạn 31/03/2027"
        )

        (draft,) = repository.drafts
        assert draft.goal_id is None and draft.goal_name == "Đà Lạt"
        assert last.questions[0].question.startswith("Mục tiêu Đà Lạt 10.000.000đ")

    @pytest.mark.asyncio
    async def test_the_model_cannot_say_new_goal_itself(self, monkeypatch):
        repository = _goals_repository()
        call = _propose(name="Đà Lạt", new_goal=True)
        service, _, _ = _chat(monkeypatch, [("", (call,))], repository)

        turn = await service.run_turn(session_id=1, user_input="Đà Lạt 10 triệu")

        assert repository.drafts == []
        assert turn.questions[0].question.startswith("Bạn đã có mục tiêu cùng tên")

    @pytest.mark.asyncio
    async def test_the_goal_tapped_now_wins_over_a_name_the_model_sends(
        self, monkeypatch
    ):
        repository = _goals_repository()
        # Another goal and an amount nobody typed: both give way to the tap.
        call = _propose(name="Mua xe", target_amount="99000000")
        service, _, _, turn = await _offer(monkeypatch, repository, [("", (call,))])

        await service.run_turn(
            session_id=1,
            user_input=f"Trả lời:\n1. {_answer_of(turn, 'Dùng mục tiêu Đà')}",
        )

        (draft,) = repository.drafts
        assert draft.goal_id == 7 and draft.goal_name == "Đà Lạt"

    @pytest.mark.asyncio
    async def test_tapping_the_same_goal_again_still_wins(self, monkeypatch):
        repository = _goals_repository()
        call = _propose(name="Mua xe", target_amount="99000000")
        service, _, _, turn = await _offer(
            monkeypatch, repository, [("Bạn chắc chứ?", ()), ("", (call,))]
        )
        tap = f"Trả lời:\n1. {_answer_of(turn, 'Dùng mục tiêu Đà')}"
        await service.run_turn(session_id=1, user_input=tap)

        await service.run_turn(session_id=1, user_input=tap)

        (draft,) = repository.drafts
        assert draft.goal_id == 7 and draft.goal_name == "Đà Lạt"

    @pytest.mark.asyncio
    async def test_a_goal_of_another_name_asked_later_is_a_new_goal(self, monkeypatch):
        repository = _goals_repository()
        service, _, _, turn = await _offer(
            monkeypatch,
            repository,
            [
                ("Đà Lạt chưa có hạn, bạn muốn hạn nào?", ()),
                ("", (_propose(name="Mua xe"),)),
            ],
        )
        await service.run_turn(
            session_id=1,
            user_input=f"Trả lời:\n1. {_answer_of(turn, 'Dùng mục tiêu Đà')}",
        )

        await service.run_turn(
            session_id=1, user_input="Thôi, để dành mua xe 10 triệu, hạn 31/03/2027"
        )

        (draft,) = repository.drafts
        assert draft.goal_id is None and draft.goal_name == "Mua xe"

    @pytest.mark.asyncio
    async def test_a_confirmed_goal_plan_ends_the_pick(self, monkeypatch):
        from test_goal_plan_tools import _confirm

        repository = _goals_repository()
        service, _, _, turn = await _offer(
            monkeypatch,
            repository,
            [("", (_ask_goal(),)), ("", (_confirm(),)), ("", (_ask_goal(),))],
        )
        pick = _answer_of(turn, "Dùng mục tiêu Đà")
        await service.run_turn(session_id=1, user_input=f"Trả lời:\n1. {pick}")
        await service.run_turn(session_id=1, user_input="Áp dụng")

        again = await service.run_turn(session_id=1, user_input="Thêm mục tiêu nữa")

        assert len(repository.drafts) == 1
        assert again.questions[0].question == "Bạn muốn lập kế hoạch cho mục tiêu nào?"


class TestASameNamedGoal:
    @pytest.mark.asyncio
    async def test_a_new_goal_named_like_one_in_progress_offers_both(self, monkeypatch):
        repository = _goals_repository()
        service, _, model = _chat(
            monkeypatch, [("", (_propose(name="  đà   LẠT "),))], repository
        )

        turn = await service.run_turn(session_id=1, user_input="đà lạt 10 triệu")

        (question,) = turn.questions
        assert question.question.startswith("Bạn đã có mục tiêu cùng tên")
        assert [item.label for item in question.options] == [
            "Dùng mục tiêu có sẵn Đà Lạt",
            "Tạo mục tiêu mới cùng tên",
        ]
        assert repository.drafts == []
        assert model.explained == []

    @pytest.mark.asyncio
    async def test_another_name_is_proposed_at_once(self, monkeypatch):
        repository = _goals_repository()
        service, _, _ = _chat(
            monkeypatch, [("", (_propose(name="Đà Lạt 2"),))], repository
        )

        await service.run_turn(session_id=1, user_input="Đà Lạt 2, hạn 31/03/2027")

        assert len(repository.drafts) == 1

    @pytest.mark.asyncio
    async def test_using_the_stored_goal_keeps_its_amount_and_date(self, monkeypatch):
        repository = _goals_repository()
        same = _propose(name="Đà Lạt")
        service, _, _ = _chat(monkeypatch, [("", (same,)), ("", (same,))], repository)
        first = await service.run_turn(session_id=1, user_input="Đà Lạt 10 triệu")

        await service.run_turn(
            session_id=1,
            user_input=f"Trả lời:\n1. {_answer_of(first, 'Dùng mục tiêu có sẵn')}",
        )

        (draft,) = repository.drafts
        assert draft.goal_id == 7
        assert str(draft.goal_target_date) == "2027-03-31"

    @pytest.mark.asyncio
    async def test_creating_a_new_goal_of_the_same_name_proposes_it(self, monkeypatch):
        repository = _goals_repository()
        same = _propose(name="Đà Lạt")
        service, _, _ = _chat(monkeypatch, [("", (same,)), ("", (same,))], repository)
        first = await service.run_turn(
            session_id=1, user_input="Đà Lạt 10 triệu, hạn 31/03/2027"
        )

        await service.run_turn(
            session_id=1,
            user_input=f"Trả lời:\n1. {_answer_of(first, 'Tạo mục tiêu mới cùng tên')}",
        )

        (draft,) = repository.drafts
        assert draft.goal_id is None and draft.goal_name == "Đà Lạt"


class TestTheGoalsRead:
    def test_only_the_owner_s_goals_in_progress_the_newest_first(self):
        from test_budget_plan_repository import USER, _Client, _Query, _result

        from app.infrastructure.repositories.budget_plans import (
            SupabaseBudgetPlanRepository,
        )

        class _Ordered(_Query):
            orders: list = []

            def order(self, column, desc=False):
                self.orders.append((column, desc))
                return self

        query = _Ordered(result=_result([{"id": 7, "name": "Đà Lạt"}]))
        client = _Client([query])

        goals = SupabaseBudgetPlanRepository(client, USER).goals_in_progress()

        assert goals == [{"id": 7, "name": "Đà Lạt"}]
        assert client.requested == ["saving_goals"]
        assert ("user_id", USER) in query.filters
        assert ("status", "in_progress") in query.filters
        assert query.orders == [("created_at", True), ("id", True)]


class TestTheArgumentsOfAGoalChoice:
    def test_a_call_that_names_no_goal_asks_which(self):
        from app.application.chat_tools import ProposeGoalPlanArgs

        arguments = ProposeGoalPlanArgs.model_validate({})

        assert arguments.goal_id is None and arguments.name is None

    def test_the_new_goal_flag_is_not_offered_to_the_model(self):
        from app.application.chat_tools import ProposeGoalPlanArgs, _clean_schema

        schema = _clean_schema(ProposeGoalPlanArgs.model_json_schema())

        assert "new_goal" not in schema["properties"]


#: The date every model call below sends, which no source holds.
MODEL_DATE = "2035-01-01"


def _offer_message(message_id: int, *iso_dates: str):
    """An assistant message offering deadline chips with these dates."""
    from app.domain.chat import ChatMessage, deadline_answer

    options = [
        {
            "label": day,
            "amount": None,
            "exclusive": False,
            "answer": deadline_answer(date.fromisoformat(day)),
        }
        for day in iso_dates
    ]
    return ChatMessage(
        id=message_id,
        session_id=1,
        sender="assistant",
        content="",
        tool_name="ask_user_question",
        tool_result={"questions": [{"question": "Hạn?", "options": options}]},
    )


def _chip(iso_date: str) -> str:
    from app.domain.chat import deadline_answer

    return deadline_answer(date.fromisoformat(iso_date))


OLD_OFFER, NEW_OFFER = ("2027-03-10", "2027-06-10"), ("2027-12-10", "2028-12-10")

#: The parts a latest user message can hold, each with what the rule makes
#: of it: a date of a source, or "closed" when it is ambiguous.
MESSAGE_PARTS = {
    "old chip": (f"Trả lời:\n1. {_chip(OLD_OFFER[0])}", "closed"),
    "new chip": (f"Trả lời:\n1. {_chip(NEW_OFFER[0])}", NEW_OFFER[0]),
    "typed": ("hạn 15/08/2027", "2027-08-15"),
    "typed iso": ("hạn 2027-09-01", "2027-09-01"),
    "slot's date": ("hạn 01/05/2027", "2027-05-01"),
    "invalid": ("hạn 31/02/2027", "closed"),
    "no year": ("hạn 15/8", "closed"),
    "short year": ("hạn 15/08/27", "closed"),
    "bare": ("15/8", "closed"),
    "relative": ("8 tháng nữa", "closed"),
    "yesterday": ("hạn hôm qua", "closed"),
    "tet": ("trước Tết", "closed"),
    "nothing": ("ok", None),
}

#: The goal slot: none, a date for the same goal, a date for another goal.
SLOTS = {
    "no slot": None,
    "same goal": {"name": "Đi Huế", "target_date": "2027-05-01"},
    "date only": {"target_date": "2027-05-01"},
    "other goal": {"name": "Mua xe", "target_date": "2027-05-01"},
}


def _expected(parts: tuple[str, ...], slot: str) -> str | None:
    """The three-source rule, stated independently of the code."""
    outcomes = [MESSAGE_PARTS[part][1] for part in parts]
    if "closed" in outcomes:
        return None
    dates = {outcome for outcome in outcomes if outcome is not None}
    if len(dates) > 1:
        return None
    if dates:
        return dates.pop()
    if slot in ("same goal", "date only"):
        return SLOTS[slot]["target_date"]
    return None


def _kept_without_a_plan(parts: tuple[str, ...], slot: str) -> str | None:
    """The slot's date after a turn with no tool call, stated independently."""
    stored = SLOTS[slot]["target_date"] if SLOTS[slot] else None
    outcomes = [MESSAGE_PARTS[part][1] for part in parts]
    dates = {outcome for outcome in outcomes if outcome not in (None, "closed")}
    if "closed" in outcomes or len(dates) > 1:
        return None
    if not dates:
        return stored
    (said,) = dates
    if "new chip" in parts:
        return said
    return stored if said == stored else None


def _message_of(parts: tuple[str, ...]) -> str:
    """The latest message holding these parts; chip answers travel as a batch."""
    if all(MESSAGE_PARTS[part][0].startswith("Trả lời:") for part in parts):
        lines = [MESSAGE_PARTS[part][0].split("\n", 1)[1][3:] for part in parts]
        return "Trả lời:\n" + "\n".join(
            f"{index}. {line}" for index, line in enumerate(lines, 1)
        )
    return "\n".join(MESSAGE_PARTS[part][0] for part in parts)


def _combinations():
    from itertools import combinations

    for size in (1, 2):
        for parts in combinations(MESSAGE_PARTS, size):
            for slot in SLOTS:
                yield parts, slot


class TestTheDeadlineHasThreeSourcesOnly:
    """Only the server's date reaches the tool: (a) a chip of the latest
    offer, (b) a full date the user typed in the latest message, (c) the
    goal slot of the same goal; anything ambiguous is asked again."""

    @pytest.mark.parametrize(
        ("parts", "slot"),
        list(_combinations()),
        ids=[f"{'+'.join(parts)}|{slot}" for parts, slot in _combinations()],
    )
    def test_the_date_is_a_source_or_absent(self, parts, slot):
        from app.application.chat_choices import with_chosen_goal
        from app.domain.chat import GoalSlots

        history = [_offer_message(1, *OLD_OFFER), _offer_message(2, *NEW_OFFER)]
        message = "\n".join(MESSAGE_PARTS[part][0] for part in parts)
        if all(MESSAGE_PARTS[part][0].startswith("Trả lời:") for part in parts):
            # Two chip answers travel as one numbered batch.
            lines = [MESSAGE_PARTS[part][0].split("\n", 1)[1][3:] for part in parts]
            message = "Trả lời:\n" + "\n".join(
                f"{index}. {line}" for index, line in enumerate(lines, 1)
            )
        goal = GoalSlots.model_validate(SLOTS[slot]) if SLOTS[slot] else None
        call = ToolCall(
            name="propose_goal_plan",
            arguments={
                "name": "Đi Huế",
                "target_amount": "10000000",
                "target_date": MODEL_DATE,
            },
        )

        bound = with_chosen_goal(call, history, message, goal)

        assert bound.arguments.get("target_date") == _expected(parts, slot)
        assert bound.arguments.get("target_date") != MODEL_DATE

    def test_the_model_s_date_reaches_the_tool_only_when_the_user_typed_it(self):
        from app.application.chat_choices import with_chosen_goal

        call = ToolCall(
            name="propose_goal_plan",
            arguments={
                "name": "Đi Huế",
                "target_amount": "1",
                "target_date": MODEL_DATE,
            },
        )

        typed = with_chosen_goal(call, [], "hạn 01/01/2035")
        untyped = with_chosen_goal(call, [], "hạn sang năm")

        assert typed.arguments["target_date"] == MODEL_DATE
        assert "target_date" not in untyped.arguments

    @pytest.mark.parametrize(
        ("parts", "slot"),
        list(_combinations()),
        ids=[f"{'+'.join(parts)}|{slot}" for parts, slot in _combinations()],
    )
    def test_a_turn_without_a_plan_keeps_only_the_same_date(self, parts, slot):
        """No tool call: a chip of the offer just made is kept; any other
        deadline the user gives drops a different stored date."""
        from app.application.chat_choices import with_goal_slots
        from app.domain.chat import BudgetSlots, GoalSlots

        history = [_offer_message(1, *OLD_OFFER), _offer_message(2, *NEW_OFFER)]
        message = _message_of(parts)
        goal = GoalSlots.model_validate(SLOTS[slot]) if SLOTS[slot] else None

        kept = with_goal_slots(BudgetSlots(goal=goal), (), history, message).goal

        found = kept.target_date.isoformat() if kept and kept.target_date else None
        assert found == _kept_without_a_plan(parts, slot)


class TestThePickAndTheSlotsAcrossTurns:
    """Codex review, round one: a pick is used up and a goal is merged."""

    @pytest.mark.asyncio
    async def test_after_hoan_lai_a_call_without_a_goal_offers_the_goals_again(
        self, monkeypatch
    ):
        repository = _goals_repository()
        service, _, _, turn = await _offer(
            monkeypatch,
            repository,
            [("", (_ask_goal(),)), ("Đã hoãn.", ()), ("", (_ask_goal(),))],
        )
        proposal = await service.run_turn(
            session_id=1,
            user_input=f"Trả lời:\n1. {_answer_of(turn, 'Dùng mục tiêu Đà')}",
        )
        await service.run_turn(
            session_id=1, user_input=f"Trả lời:\n1. {_answer_of(proposal, 'Hoãn lại')}"
        )

        again = await service.run_turn(session_id=1, user_input="Mục tiêu khác nhé")

        assert len(repository.drafts) == 1
        assert again.tool_calls[0].arguments["goal_id"] is None
        assert again.questions[0].question == "Bạn muốn lập kế hoạch cho mục tiêu nào?"

    @pytest.mark.asyncio
    async def test_a_deadline_alone_keeps_the_name_and_the_amount(self, monkeypatch):
        service, chat, _ = _chat(
            monkeypatch,
            [
                ("", (_propose(target_date="2026-12-10"),)),
                ("", (_ask_goal(target_date="2027-03-31"),)),
            ],
            _goals_repository(),
        )
        await service.run_turn(session_id=1, user_input="Đi Huế 10 triệu, hạn hôm nay")

        await service.run_turn(session_id=1, user_input="Hạn 31/03/2027")

        assert _goal(chat) == {
            "name": "Đi Huế",
            "target_amount": "10000000",
            "target_date": "2027-03-31",
        }

    @pytest.mark.asyncio
    async def test_another_goal_starts_its_slot_over(self, monkeypatch):
        new_goal = _propose(
            name="Mua xe",
            target_amount=None,
            ratio=0.5,
            base_amount="20000000",
            target_date=None,
        )
        service, chat, _ = _chat(
            monkeypatch, [("", (_propose(),)), ("", (new_goal,))], _goals_repository()
        )
        await service.run_turn(session_id=1, user_input="Đi Huế 10 triệu, 31/03/2027")

        await service.run_turn(
            session_id=1, user_input="Thôi, mua xe, nửa của 20 triệu"
        )

        # Đi Huế's deadline does not carry over to the new goal.
        assert _goal(chat) == {
            "name": "Mua xe",
            "ratio": 0.5,
            "base_amount": "20000000",
        }


class TestTheDeadlineIsTheUsersTap:
    """Codex review, round three: the model's date never beats a tap."""

    @staticmethod
    async def _tap_three_months(monkeypatch, then):
        repository = _goals_repository()
        service, chat, _ = _chat(
            monkeypatch,
            [
                (
                    "",
                    (
                        _ask(
                            {"label": "3 tháng", "months_ahead": 3},
                            {"label": "6 tháng", "months_ahead": 6},
                        ),
                    ),
                ),
                *then,
            ],
            repository,
        )
        asked = await service.run_turn(session_id=1, user_input="Đi Huế 10 triệu")
        option = asked.questions[0].options[0]
        return service, repository, option.answer

    @pytest.mark.asyncio
    async def test_a_tapped_deadline_replaces_the_model_s_date(self, monkeypatch):
        service, repository, answer = await self._tap_three_months(
            monkeypatch, [("", (_propose(target_date="2027-12-31"),))]
        )

        await service.run_turn(session_id=1, user_input=f"Trả lời:\n1. {answer}")

        (draft,) = repository.drafts
        assert f"({draft.goal_target_date.isoformat()})" in answer
        assert draft.goal_target_date.isoformat() != "2027-12-31"

    @pytest.mark.asyncio
    async def test_a_date_typed_after_the_tap_is_the_user_s(self, monkeypatch):
        service, repository, answer = await self._tap_three_months(
            monkeypatch,
            [("Cần bao nhiêu tiền?", ()), ("", (_propose(target_date="2027-08-15"),))],
        )
        await service.run_turn(session_id=1, user_input=f"Trả lời:\n1. {answer}")

        await service.run_turn(session_id=1, user_input="À, hạn 15/08/2027 nhé")

        (draft,) = repository.drafts
        assert draft.goal_target_date.isoformat() == "2027-08-15"

    @pytest.mark.asyncio
    async def test_an_iso_date_typed_after_the_tap_is_the_user_s(self, monkeypatch):
        service, repository, answer = await self._tap_three_months(
            monkeypatch,
            [("Cần bao nhiêu tiền?", ()), ("", (_propose(target_date="2027-08-15"),))],
        )
        await service.run_turn(session_id=1, user_input=f"Trả lời:\n1. {answer}")

        await service.run_turn(session_id=1, user_input="Đổi hạn sang 2027-08-15")

        (draft,) = repository.drafts
        assert draft.goal_target_date.isoformat() == "2027-08-15"

    @pytest.mark.asyncio
    async def test_a_typed_date_beats_another_date_from_the_model(self, monkeypatch):
        service, repository, answer = await self._tap_three_months(
            monkeypatch,
            [("Cần bao nhiêu tiền?", ()), ("", (_propose(target_date="2035-01-01"),))],
        )
        await service.run_turn(session_id=1, user_input=f"Trả lời:\n1. {answer}")

        await service.run_turn(session_id=1, user_input="Đổi hạn sang 2027-08-15")

        (draft,) = repository.drafts
        assert draft.goal_target_date.isoformat() == "2027-08-15"

    @pytest.mark.asyncio
    async def test_two_typed_dates_are_asked_again(self, monkeypatch):
        service, repository, answer = await self._tap_three_months(
            monkeypatch,
            [("Cần bao nhiêu tiền?", ()), ("", (_propose(target_date="2027-08-15"),))],
        )
        await service.run_turn(session_id=1, user_input=f"Trả lời:\n1. {answer}")

        await service.run_turn(
            session_id=1, user_input="Hạn 15/08/2027 hoặc 2027-09-01"
        )

        assert repository.drafts == []

    @staticmethod
    async def _two_offers(monkeypatch, then):
        """Two deadline offers; the model's later call names the older date."""
        repository = _goals_repository()
        first = _ask(
            {"label": "3 tháng", "months_ahead": 3},
            {"label": "6 tháng", "months_ahead": 6},
        )
        second = _ask(
            {"label": "12 tháng", "months_ahead": 12},
            {"label": "24 tháng", "months_ahead": 24},
        )
        service, _, _ = _chat(
            monkeypatch, [("", (first,)), ("", (second,)), *then], repository
        )
        older = await service.run_turn(session_id=1, user_input="Đi Huế 10 triệu")
        newer = await service.run_turn(session_id=1, user_input="Xa hơn được không?")
        return service, repository, older, newer

    @pytest.mark.asyncio
    async def test_an_older_answer_after_a_newer_pick_is_asked_again(self, monkeypatch):
        old_date = _propose(target_date="2027-03-10")
        service, repository, older, newer = await self._two_offers(
            monkeypatch, [("Ok", ()), ("", (old_date,))]
        )
        chosen = newer.questions[0].options[0].answer
        await service.run_turn(session_id=1, user_input=f"Trả lời:\n1. {chosen}")

        stale = older.questions[0].options[0].answer
        turn = await service.run_turn(session_id=1, user_input=f"Trả lời:\n1. {stale}")

        assert repository.drafts == []
        assert turn.tool_calls[0].arguments.get("target_date") is None

    @pytest.mark.asyncio
    async def test_an_older_answer_before_any_newer_pick_is_asked_again(
        self, monkeypatch
    ):
        """Codex round six, high: nothing newer was tapped before it."""
        old_date = _propose(target_date="2027-03-10")
        service, repository, older, _ = await self._two_offers(
            monkeypatch, [("", (old_date,))]
        )

        stale = older.questions[0].options[0].answer
        turn = await service.run_turn(session_id=1, user_input=f"Trả lời:\n1. {stale}")

        assert repository.drafts == []
        assert turn.tool_calls[0].arguments.get("target_date") is None

    @pytest.mark.asyncio
    async def test_the_tapped_date_does_not_come_back_after_a_wrong_one(
        self, monkeypatch
    ):
        """The slot forgets a date the user corrected, even wrongly."""
        service, repository, answer = await self._tap_three_months(
            monkeypatch,
            [
                ("Cần bao nhiêu tiền?", ()),
                ("Ngày đó không có, bạn chọn lại nhé.", ()),
                ("", (_propose(target_date=None),)),
            ],
        )
        await service.run_turn(session_id=1, user_input=f"Trả lời:\n1. {answer}")
        await service.run_turn(session_id=1, user_input="Đổi hạn sang 31/02/2027")

        turn = await service.run_turn(session_id=1, user_input="10 triệu")

        assert repository.drafts == []
        assert turn.tool_calls[0].arguments.get("target_date") is None

    @pytest.mark.asyncio
    async def test_a_date_tapped_before_the_amount_is_kept_for_the_plan(
        self, monkeypatch
    ):
        """Source (c): the server keeps the tapped date in the goal slot."""
        service, repository, answer = await self._tap_three_months(
            monkeypatch,
            [
                ("Cần bao nhiêu tiền?", ()),
                ("", (_propose(target_date="2035-01-01"),)),
            ],
        )
        await service.run_turn(session_id=1, user_input=f"Trả lời:\n1. {answer}")

        await service.run_turn(session_id=1, user_input="10 triệu")

        (draft,) = repository.drafts
        assert f"({draft.goal_target_date.isoformat()})" in answer

    @pytest.mark.asyncio
    async def test_a_wrong_date_in_a_plan_turn_drops_the_kept_one(self, monkeypatch):
        """A call left without a date drops the slot's date of the same goal."""
        repository = _goals_repository()
        service, _, _ = _chat(
            monkeypatch,
            [
                ("", (_propose(),)),
                ("", (_propose(target_date="2027-02-28"),)),
                ("", (_propose(target_date=None),)),
            ],
            repository,
        )
        await service.run_turn(
            session_id=1, user_input="Đi Huế 10 triệu, hạn 31/03/2027"
        )
        await service.run_turn(session_id=1, user_input="Đổi hạn sang 31/02/2027")

        turn = await service.run_turn(session_id=1, user_input="ok")

        assert len(repository.drafts) == 1
        assert turn.tool_calls[0].arguments.get("target_date") is None

    @pytest.mark.asyncio
    async def test_a_date_typed_without_a_plan_is_not_kept_for_the_goal(
        self, monkeypatch
    ):
        """Codex: the date may be another goal's; only a chip tap is kept."""
        repository = _goals_repository()
        service, _, _ = _chat(
            monkeypatch,
            [
                ("", (_propose(target_date=None),)),
                (
                    "",
                    (
                        _ask(
                            {"label": "3 tháng", "months_ahead": 3},
                            {"label": "6 tháng", "months_ahead": 6},
                        ),
                    ),
                ),
                ("Ok", ()),
                ("", (_propose(target_date=None),)),
            ],
            repository,
        )
        await service.run_turn(session_id=1, user_input="Đi Huế 10 triệu")
        await service.run_turn(session_id=1, user_input="Hạn thì sao?")
        await service.run_turn(session_id=1, user_input="Mua xe, hạn 15/08/2027")

        turn = await service.run_turn(session_id=1, user_input="ok")

        assert repository.drafts == []
        assert turn.tool_calls[0].arguments.get("target_date") is None

    @pytest.mark.asyncio
    async def test_another_typed_date_without_a_plan_drops_the_tapped_one(
        self, monkeypatch
    ):
        """Codex round two: the old date must not come back after "ok"."""
        service, repository, answer = await self._tap_three_months(
            monkeypatch,
            [
                ("Cần bao nhiêu tiền?", ()),
                ("Ok", ()),
                ("", (_propose(target_date=None),)),
            ],
        )
        await service.run_turn(session_id=1, user_input=f"Trả lời:\n1. {answer}")
        await service.run_turn(session_id=1, user_input="Đổi hạn sang 20/09/2027")

        turn = await service.run_turn(session_id=1, user_input="ok")

        assert repository.drafts == []
        assert turn.tool_calls[0].arguments.get("target_date") is None

    @pytest.mark.asyncio
    async def test_a_date_that_does_not_exist_is_asked_again(self, monkeypatch):
        """Codex round six, medium: 31/02 must not keep the tapped date."""
        service, repository, answer = await self._tap_three_months(
            monkeypatch,
            [("Cần bao nhiêu tiền?", ()), ("", (_propose(target_date="2027-03-10"),))],
        )
        await service.run_turn(session_id=1, user_input=f"Trả lời:\n1. {answer}")

        turn = await service.run_turn(
            session_id=1, user_input="Đổi hạn sang 31/02/2027"
        )

        assert repository.drafts == []
        assert turn.tool_calls[0].arguments.get("target_date") is None

    @pytest.mark.asyncio
    async def test_a_date_tapped_before_a_stored_goal_is_not_its_date(
        self, monkeypatch
    ):
        """A date kept with no goal yet belongs to a new goal, not a stored one."""
        service, repository, answer = await self._tap_three_months(
            monkeypatch, [("", (_ask_goal(),)), ("", (_ask_goal(),))]
        )
        offer = await service.run_turn(
            session_id=1, user_input=f"Trả lời:\n1. {answer}"
        )

        await service.run_turn(
            session_id=1,
            user_input=f"Trả lời:\n1. {_answer_of(offer, 'Dùng mục tiêu Đà')}",
        )

        (draft,) = repository.drafts
        assert draft.goal_id == 7
        assert draft.goal_target_date.isoformat() == "2027-03-31"

    @pytest.mark.asyncio
    async def test_a_stored_goal_tapped_now_keeps_its_own_date(self, monkeypatch):
        repository = _goals_repository()
        stray = _ask_goal(target_date="2030-01-01")
        service, _, _, turn = await _offer(monkeypatch, repository, [("", (stray,))])

        await service.run_turn(
            session_id=1,
            user_input=f"Trả lời:\n1. {_answer_of(turn, 'Dùng mục tiêu Đà')}",
        )

        (draft,) = repository.drafts
        assert draft.goal_id == 7
        assert draft.goal_target_date.isoformat() == "2027-03-31"


class TestTheGoalSectionOfThePrompt:
    """The prompt's goal rules; whether Gemini follows them is not tested here."""

    @staticmethod
    def _section() -> str:
        from app.infrastructure.ai.chat.gemini_chat import SYSTEM_PROMPT

        section = SYSTEM_PROMPT[SYSTEM_PROMPT.index("5. MỤC TIÊU TIẾT KIỆM") :]
        return section[: section.index("PHÂN VÙNG DỮ LIỆU")]

    def test_confirm_needs_the_tap_token_of_the_latest_message(self):
        rules = self._section()

        assert "TUYỆT ĐỐI không gọi confirm_goal_plan" in rules
        assert "(mã đề xuất <proposal_id>/<option_id>)" in rules
        assert "Hoãn lại, chưa áp dụng" in rules

    def test_the_deadline_is_asked_with_chips_and_the_amount_in_words(self):
        rules = self._section()

        assert "months_ahead 3, 6 và\n     12" in rules
        assert "YYYY-MM-DD" in rules
        assert "hỏi bằng văn\n     bản trong một lượt riêng" in rules

    def test_the_model_names_no_goal_and_no_figure(self):
        rules = self._section()

        assert "Không tự đặt goal_id hay saved_previous_target" in rules
        assert "đừng nhắc con số nào ngoài kết quả tool" in rules
        assert "Mỗi lượt chỉ gọi MỘT tool" in rules

    def test_a_missing_plan_leads_to_planning(self):
        assert "chưa có kế hoạch hiện hành" in self._section()

    def test_relative_dates_are_asked_again(self):
        assert '"8 tháng nữa"' in self._section()

    def test_the_section_is_short(self):
        assert 25 <= self._section().count("\n") <= 40
