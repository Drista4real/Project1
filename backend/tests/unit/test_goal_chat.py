"""How the chat asks for a goal and keeps what it collected (ADR 0018).

The model never writes a figure or a date the user did not give: the server
computes the deadline chips, reads the goals it offers and answers a goal
plan in its own words.
"""

from datetime import UTC, date, datetime
from unittest.mock import Mock

import pytest
from pydantic import ValidationError

import app.api.v1.chat_tools as chat_tools
from app.application.chat_tools import AskUserQuestionArgs, QuestionOptionArgs
from app.domain.chat import ToolCall, months_later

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
