"""Read a question batch consistently from live and persisted tool results."""

import re
from typing import Any

from app.domain.chat import CHOICE_TOOLS, ChatQuestion, ChatQuestionOption


def _strip_number(question: str) -> str:
    """Remove a number the model put in front of the question.

    The client numbers the questions of a batch itself, and the model reads
    the questions back by that number. A number in the question text would
    show up twice on the screen.
    """
    return re.sub(r"^\s*\d+[.)]\s*", "", question).strip() or question.strip()


def decode_questions(
    tool_name: str | None, result: dict[str, Any] | None
) -> tuple[ChatQuestion, ...]:
    """Decode only tools that can offer choices to the user."""
    if tool_name not in CHOICE_TOOLS or not isinstance(result, dict):
        return ()
    raw_questions = result.get("questions") or []
    questions: list[ChatQuestion] = []
    for raw in raw_questions:
        if not isinstance(raw, dict):
            continue
        options = tuple(
            ChatQuestionOption(
                label=str(item.get("label") or ""),
                amount=(
                    str(item["amount"]) if item.get("amount") is not None else None
                ),
                exclusive=bool(item.get("exclusive")),
                answer=str(item.get("answer") or item.get("label") or ""),
            )
            for item in (raw.get("options") or [])
            if isinstance(item, dict) and item.get("label")
        )
        if not options:
            continue
        questions.append(
            ChatQuestion(
                question=_strip_number(str(raw.get("question") or "")),
                options=options,
                multi_select=bool(raw.get("multi_select")),
            )
        )
    return tuple(questions)


def question_labels(questions: tuple[ChatQuestion, ...]) -> tuple[str, ...]:
    """Flatten the labels for clients that still render a single group."""
    return tuple(option.label for question in questions for option in question.options)
