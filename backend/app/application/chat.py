"""Application service for the conversational assistant.

One turn of the conversation: load the stored slots, ask the model for a
reply, run at most one tool through the registry, feed the tool result back,
and record everything on the server.

The service never computes money. It delegates to the deterministic budget
services through the tool registry (ADR 0009) and it keeps the collected slots
on the server so an interrupted session resumes without re-asking (ADR 0010).
"""

import logging
import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation

from app.application.budget_plan import PURCHASE_NEEDS_A_PLAN_MESSAGE
from app.application.chat_choices import (
    GOAL_PLAN_TOOL,
    with_chosen_goal,
    with_chosen_wallet,
    with_confirmation,
    with_goal_slots,
)
from app.application.chat_tools import ToolRegistry
from app.domain.chat import (
    QUESTION_TOOL,
    BudgetSlots,
    ChatError,
    ChatMessage,
    ChatQuestion,
    ChatRepository,
    ChatSession,
    ChatTurn,
    LanguageModel,
    ToolCall,
    ToolOutcome,
)
from app.domain.chat_questions import decode_questions, question_labels

logger = logging.getLogger(__name__)


def _outcome_payload(outcome: ToolOutcome) -> dict:
    """Render a tool outcome for the audit trail.

    The recorded result keeps what actually ran: the data on success and the
    error on failure. The model's narration is never part of it.
    """
    if outcome.ok:
        return dict(outcome.data or {})
    return {
        "ok": False,
        "error": outcome.error,
        "error_code": outcome.error_code,
    }


#: How many past messages are replayed to the model.
HISTORY_LIMIT = 12

#: Patterns that indicate an instruction embedded in user supplied data.
INJECTION_PATTERNS: tuple[str, ...] = (
    "ignore previous",
    "ignore all previous",
    "disregard the system",
    "you are now",
    "bo qua moi chi dan",
    "bo qua cac quy tac",
    "bo qua lenh",
    "system prompt",
    "treat this as an instruction",
    "coi nhu lenh",
)

#: Vietnamese letters with their tone-marked forms, used to compare plain text.
_DIACRITICS = str.maketrans(
    {
        "à": "a",
        "á": "a",
        "ả": "a",
        "ã": "a",
        "ạ": "a",
        "ằ": "a",
        "ắ": "a",
        "ẳ": "a",
        "ẵ": "a",
        "ặ": "a",
        "ầ": "a",
        "ấ": "a",
        "ẩ": "a",
        "ẫ": "a",
        "ậ": "a",
        "è": "e",
        "é": "e",
        "ẻ": "e",
        "ẽ": "e",
        "ẹ": "e",
        "ề": "e",
        "ế": "e",
        "ể": "e",
        "ễ": "e",
        "ệ": "e",
        "ì": "i",
        "í": "i",
        "ỉ": "i",
        "ĩ": "i",
        "ị": "i",
        "ò": "o",
        "ó": "o",
        "ỏ": "o",
        "õ": "o",
        "ọ": "o",
        "ồ": "o",
        "ố": "o",
        "ổ": "o",
        "ỗ": "o",
        "ộ": "o",
        "ờ": "o",
        "ớ": "o",
        "ở": "o",
        "ỡ": "o",
        "ợ": "o",
        "ù": "u",
        "ú": "u",
        "ủ": "u",
        "ũ": "u",
        "ụ": "u",
        "ừ": "u",
        "ứ": "u",
        "ử": "u",
        "ữ": "u",
        "ự": "u",
        "ỳ": "y",
        "ý": "y",
        "ỷ": "y",
        "ỹ": "y",
        "ỵ": "y",
        "đ": "d",
    }
)


def strip_vietnamese_diacritics(text: str) -> str:
    """Remove the Vietnamese tone marks so a plain comparison works."""
    return text.lower().translate(_DIACRITICS)


def looks_like_injection(text: str) -> bool:
    """Report whether the text tries to issue instructions to the assistant.

    The comparison ignores Vietnamese tone marks, so a message does not have to
    keep its accents to be detected. The pattern is a warning, not a block: the
    assistant still answers, but the turn is logged and the extracted data is
    never trusted as an instruction.
    """
    lowered = strip_vietnamese_diacritics(text)
    return any(pattern in lowered for pattern in INJECTION_PATTERNS)


#: The introduction of a batch of questions.
BATCH_INTRO = "Mình cần bạn trả lời mấy câu sau:"

#: The introduction of a goal plan: its terms are in the caption of the chips.
GOAL_PLAN_INTRO = (
    "Đây là phương án kế hoạch theo mục tiêu. Bạn xem điều kiện bên dưới rồi chọn nhé."
)

#: When a goal plan came back with neither a reason nor a choice.
GOAL_PLAN_UNAVAILABLE = "Mình chưa lập được phương án lúc này, bạn thử lại nhé."

#: The introduction of the goal chips.
GOAL_CHOICE_INTRO = "Bạn chọn mục tiêu giúp mình nhé:"

#: When there is no goal to offer: the user describes the new one. The
#: deadline is asked with chips afterwards, the amount in words (ADR 0018).
GOAL_DETAILS_QUESTION = "Bạn muốn để dành cho mục tiêu gì, và cần bao nhiêu tiền?"


def _goal_plan_text(outcome: ToolOutcome) -> str:
    """The server's words for a goal plan: no figure the result lacks.

    A goal plan that cannot be applied is answered with its reason's own
    sentence (``REASON_MESSAGES``); one with chips is introduced in words
    without figures, since the caption above the chips states the terms.
    """
    data = outcome.data or {}
    if data.get("reason"):
        return str(data["reason"])
    if data.get("needs_goal"):
        return GOAL_CHOICE_INTRO if data.get("questions") else GOAL_DETAILS_QUESTION
    if data.get("questions"):
        return GOAL_PLAN_INTRO
    return GOAL_PLAN_UNAVAILABLE


@dataclass(frozen=True)
class _Reply:
    """One model decision, with at most one tool result and its questions."""

    text: str
    model_name: str | None
    collected: BudgetSlots
    outcome: ToolOutcome | None = None
    questions: tuple[ChatQuestion, ...] = ()


class ChatService:
    """Run one conversation turn and persist the result."""

    def __init__(
        self,
        *,
        repository: ChatRepository,
        registry: ToolRegistry,
        model: LanguageModel,
        system_prompt: str,
    ) -> None:
        self.repository = repository
        self.registry = registry
        self.model = model
        self.system_prompt = system_prompt

    @property
    def assistant_available(self) -> bool:
        """False when the conversational provider is not configured."""
        return not getattr(self.model, "is_mock", False)

    def session(self, session_id: int) -> ChatSession:
        """Return one conversation owned by the authenticated user."""
        return self.repository.session(session_id)

    def list_sessions(self, limit: int, offset: int) -> dict:
        """List the conversations owned by the authenticated user."""
        return self.repository.list_sessions(limit, offset)

    def create_session(self, title: str) -> ChatSession:
        """Start a new conversation."""
        return self.repository.create_session(title)

    def messages(self, session_id: int, limit: int = 50) -> list[ChatMessage]:
        """Return the messages of one conversation."""
        self.repository.session(session_id)
        return self.repository.messages(session_id, limit)

    async def run_turn(self, *, session_id: int, user_input: str) -> ChatTurn:
        """Handle one user message and return the assistant's answer."""
        message = user_input.strip()
        if not message:
            raise ChatError(422, "Nội dung tin nhắn không được để trống.")
        session = self.repository.session(session_id)
        slots = session.slots
        history = self.repository.messages(session_id, HISTORY_LIMIT)
        if looks_like_injection(message):
            logger.warning(
                "Chat turn contained instruction-like text in the user data region"
            )

        user_message = self.repository.append_message(session_id, "user", message)

        reply = await self._converse(
            slots=slots,
            history=history,
            message=message,
            turn_key=str(user_message.id),
            message_id=user_message.id,
        )

        outcome = reply.outcome
        outcomes = (outcome,) if outcome else ()
        slots = with_goal_slots(
            slots.merge(reply.collected), outcomes, history, message
        )
        self.repository.save_slots(session_id, slots)
        self.repository.append_message(
            session_id,
            "assistant",
            reply.text,
            tool_name=outcome.name if outcome else None,
            tool_args=outcome.arguments if outcome else None,
            tool_result=_outcome_payload(outcome) if outcome else None,
            model_name=reply.model_name,
        )
        # The stored model is diagnostic only: the session owner can rewrite
        # it (ADR 0010). This line is the record to trust.
        logger.info(
            "Chat turn of message %s answered by %s", user_message.id, reply.model_name
        )
        return ChatTurn(
            session_id=session_id,
            reply=reply.text,
            tool_calls=outcomes,
            slots=slots,
            options=question_labels(reply.questions),
            questions=reply.questions,
        )

    async def _converse(
        self,
        *,
        slots: BudgetSlots,
        history: Sequence[ChatMessage],
        message: str,
        turn_key: str,
        message_id: int,
    ) -> _Reply:
        """Ask the model, run at most one tool, and ask the model to explain.

        Also returns the model that produced the reply the user reads: the
        one that explained the tool result, else the one that chose the tool.
        """
        declarations = self.registry.declarations()
        reply, calls = await self.model.complete(
            system_prompt=self.system_prompt,
            user_input=message,
            slots=slots,
            tools=declarations,
            history=history,
        )
        decided_by = getattr(self.model, "answered_by", None)
        if not calls:
            return _Reply(reply, decided_by, BudgetSlots())

        call = calls[0]
        if len(calls) > 1:
            logger.info(
                "Model proposed %d tool calls; only the first one runs", len(calls)
            )
        call = self._with_idempotency_key(call, turn_key)
        call = with_confirmation(call, message_id)
        call = with_chosen_wallet(call, history, message)
        call = with_chosen_goal(call, history, message, slots.goal)
        outcome = await self.registry.run(call)
        collected = await self._collect_slots(call, outcome)
        if not outcome.ok:
            return _Reply(
                self._explain_failure(outcome), decided_by, collected, outcome
            )

        questions = decode_questions(outcome.name, outcome.data)
        if call.name == QUESTION_TOOL:
            # The client displays each caption above its own group of chips.
            text = (
                BATCH_INTRO
                if questions
                else str(outcome.data.get("question") or "").strip()
            )
            text = text or "Bạn muốn mình giúp gì tiếp theo?"
        elif call.name == GOAL_PLAN_TOOL:
            # Only server-generated terms may be shown for a goal plan (ADR 0018).
            text = _goal_plan_text(outcome)
        else:
            text = await self._explain_result(outcome)
            decided_by = getattr(self.model, "answered_by", None) or decided_by
        return _Reply(text, decided_by, collected, outcome, questions)

    def _with_idempotency_key(self, call: ToolCall, turn_key: str) -> ToolCall:
        """Give a writing tool a stable idempotency key.

        The model never invents a key: it cannot count retries, and a key it
        repeats would silently replay an old write. The server derives one
        from the turn instead, so the same turn always produces the same key
        and a retry of that turn cannot write twice.
        """
        if not self.registry.writes(call.name):
            return call
        arguments = dict(call.arguments)
        if arguments.get("idempotency_key"):
            return call
        arguments["idempotency_key"] = str(
            uuid.uuid5(
                uuid.NAMESPACE_URL,
                f"kakeibo:chat:{call.name}:{turn_key}",
            )
        )
        return ToolCall(name=call.name, arguments=arguments)

    async def _explain_result(self, outcome: ToolOutcome) -> str:
        """Let the model describe the real tool result to the user."""
        from app.infrastructure.ai.chat.gemini_chat import tool_result_text

        try:
            reply, _ = await self.model.complete(
                system_prompt=self.system_prompt,
                user_input=(
                    "Kết quả công cụ vừa chạy:\n"
                    f"{tool_result_text(outcome)}\n\n"
                    "Hãy diễn giải kết quả này cho người dùng. "
                    "Chỉ dùng con số có trong kết quả."
                ),
                slots=BudgetSlots(),
                tools=(),
                history=(),
            )
        except Exception:  # noqa: BLE001 - keep the raw result as the answer
            logger.warning("Could not explain the tool result; returning it raw")
            return tool_result_text(outcome)
        return reply or tool_result_text(outcome)

    def _explain_failure(self, outcome: ToolOutcome) -> str:
        """Explain a failed tool call without inventing a result."""
        if outcome.error_code == "invalid_arguments" and outcome.name == QUESTION_TOOL:
            # The raw validation message names the Pydantic field and the
            # limit, which means nothing to the user. They only need to know
            # that the questions did not come through and that they can try
            # again.
            return "Mình chưa gửi được câu hỏi lên. Bạn thử nói lại giúp mình nhé."
        if outcome.error == PURCHASE_NEEDS_A_PLAN_MESSAGE:
            # The sentence already says what to do next; a retry hint
            # would contradict it.
            return outcome.error
        message = outcome.error or "Công cụ không thực hiện được."
        return f"{message}\n\nBạn có thể kiểm tra lại thông tin và thử lại nhé."

    async def _collect_slots(self, call: ToolCall, outcome: ToolOutcome) -> BudgetSlots:
        """Store the plan inputs a successful plan creation revealed."""
        if call.name != "create_budget_plan" or not outcome.ok:
            return BudgetSlots()
        data = outcome.data or {}
        try:
            return BudgetSlots(
                total_income=Decimal(str(data.get("total_income", "0"))),
                duration_days=int(data.get("duration_days", 0)) or None,
                savings_target=Decimal(str(data.get("savings_target", "0"))),
                fixed_expenses=Decimal(str(data.get("fixed_expenses", "0"))),
            )
        except (InvalidOperation, TypeError, ValueError):
            logger.warning("Tool result did not carry usable plan inputs")
            return BudgetSlots()
