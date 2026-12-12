"""Application service for the conversational assistant.

One turn of the conversation: load the stored slots, ask the model for a
reply, run at most one tool through the registry, feed the tool result back,
and record everything on the server.

The service never computes money. It delegates to the deterministic budget
services through the tool registry (ADR 0009) and it keeps the collected slots
on the server so an interrupted session resumes without re-asking (ADR 0010).
"""

import logging
import re
import uuid
from collections.abc import Sequence
from datetime import date
from decimal import Decimal, InvalidOperation

from app.application.budget_plan import PURCHASE_NEEDS_A_PLAN_MESSAGE
from app.application.chat_tools import ToolRegistry
from app.domain.budget_plan import BudgetPlanCreateInput, GroupRatios
from app.domain.chat import (
    CHOICE_TOOLS,
    CONFIRM_TOOLS,
    DEADLINE_TOKEN,
    GOAL_NEW,
    GOAL_NEW_SAME_NAME,
    GOAL_SLOTS,
    GOAL_TOKEN,
    WALLET_TOOLS,
    BudgetSlots,
    ChatError,
    ChatMessage,
    ChatQuestion,
    ChatQuestionOption,
    ChatRepository,
    ChatSession,
    ChatTurn,
    GoalSlots,
    LanguageModel,
    PlaceSuggestion,
    ToolCall,
    ToolOutcome,
    same_goal_name,
    wallet_answer,
)
from app.domain.transactions import TransactionError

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

#: The model proposes at most one tool call per turn.
MAX_TOOL_CALLS = 1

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
        "à": "a", "á": "a", "ả": "a", "ã": "a", "ạ": "a",
        "ằ": "a", "ắ": "a", "ẳ": "a", "ẵ": "a", "ặ": "a",
        "ầ": "a", "ấ": "a", "ẩ": "a", "ẫ": "a", "ậ": "a",
        "è": "e", "é": "e", "ẻ": "e", "ẽ": "e", "ẹ": "e",
        "ề": "e", "ế": "e", "ể": "e", "ễ": "e", "ệ": "e",
        "ì": "i", "í": "i", "ỉ": "i", "ĩ": "i", "ị": "i",
        "ò": "o", "ó": "o", "ỏ": "o", "õ": "o", "ọ": "o",
        "ồ": "o", "ố": "o", "ổ": "o", "ỗ": "o", "ộ": "o",
        "ờ": "o", "ớ": "o", "ở": "o", "ỡ": "o", "ợ": "o",
        "ù": "u", "ú": "u", "ủ": "u", "ũ": "u", "ụ": "u",
        "ừ": "u", "ứ": "u", "ử": "u", "ữ": "u", "ự": "u",
        "ỳ": "y", "ý": "y", "ỷ": "y", "ỹ": "y", "ỵ": "y",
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


#: The tool the assistant uses to ask a multiple-choice question.
QUESTION_TOOL = "ask_user_question"


def _strip_number(question: str) -> str:
    """Remove a number the model put in front of the question.

    The client numbers the questions of a batch itself, and the model reads
    the questions back by that number. A number in the question text would
    show up twice on the screen.
    """
    return re.sub(r"^\s*\d+[.)]\s*", "", question).strip() or question.strip()


def _question_questions(outcomes: tuple[ToolOutcome, ...]) -> tuple[ChatQuestion, ...]:
    """Read the offered questions out of the question tool's result.

    Only a successful question carries questions: a failed call is an error
    the user must be told about, not a set of choices to tap.
    """
    for outcome in outcomes:
        if outcome.name not in CHOICE_TOOLS or not outcome.ok:
            continue
        data = outcome.data or {}
        raw_questions = data.get("questions") or []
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
    return ()


def _question_options(outcomes: tuple[ToolOutcome, ...]) -> tuple[str, ...]:
    """Read the flat list of labels out of the question tool's result.

    The client renders the questions as separate chip groups, so the flat list
    is only kept for the older clients that expect a single group.
    """
    labels: list[str] = []
    for question in _question_questions(outcomes):
        labels.extend(option.label for option in question.options)
    return tuple(labels)


def _chosen_wallet(history: Sequence[ChatMessage], message: str) -> int | None:
    """The wallet the user picked from the latest wallet offer of the server.

    A pick is the answer of a wallet chip, or the name of an offered wallet
    typed by the user when no other offered wallet shares it. A new offer or
    a confirmed purchase starts a new choice, so a pick serves one purchase.
    """
    offered: list = []
    chosen: int | None = None
    turns = [(item.sender, item.content, item.tool_result) for item in history]
    for sender, content, result in [*turns, ("user", message, None)]:
        if sender != "user":
            if isinstance(result, dict) and isinstance(result.get("wallets"), list):
                offered = result["wallets"]
                chosen = None
            # A confirmed purchase used the pick up; the next one needs its own.
            if isinstance(result, dict) and result.get("rebalanced") is True:
                chosen = None
            continue
        said = _answers(content)
        names = [str(wallet.get("name") or "").casefold() for wallet in offered]
        for wallet, name in zip(offered, names, strict=True):
            label = str(wallet.get("name") or "")
            answer = wallet_answer(label, wallet.get("account_id"))
            by_name = name in said and names.count(name) == 1
            if by_name or answer.casefold() in said:
                chosen = wallet.get("account_id")
    return chosen


def _answers(text: str) -> set[str]:
    """What a user message answers, case-folded.

    The client sends tapped chips as "Trả lời:" followed by numbered lines,
    several picks of one question joined by " | "; a typed reply is the
    whole message.
    """
    said = {text.strip().casefold()}
    for line in text.splitlines():
        line = re.sub(r"^\s*\d+[.)]\s*", "", line)
        said.update(part.strip().casefold() for part in line.split(" | "))
    return said - {""}


def _with_chosen_wallet(
    call: ToolCall, history: Sequence[ChatMessage], message: str
) -> ToolCall:
    """Keep a wallet id only when it is the one the user picked (ADR 0014).

    The model may guess an id the owner really has; that proves nothing about
    the user's choice. A guess is dropped, so the tool asks for the wallet.
    """
    picked = call.arguments.get("account_id")
    if call.name not in WALLET_TOOLS or picked is None:
        return call
    if str(picked) == str(_chosen_wallet(history, message)):
        return call
    logger.info("Dropped a wallet the user did not pick for %s", call.name)
    arguments = {key: value for key, value in call.arguments.items()
                 if key != "account_id"}
    return ToolCall(name=call.name, arguments=arguments)


def _chosen_goal(history: Sequence[ChatMessage], message: str) -> dict | None:
    """The goal the user picked from the latest goal offer of the server.

    A pick is the token of a goal chip, "(mã mục tiêu <id>…)", that the
    latest offer holds, or the answer of its "Tạo mục tiêu mới" chip. A new
    offer or a confirmed goal plan starts a new choice (ADR 0018, as ADR
    0014 for wallets). The pick stays until then, so the questions that
    follow it do not offer the chips again.
    """
    offered: list = []
    chosen: dict | None = None
    turns = [(item.sender, item.content, item.tool_name, item.tool_result)
             for item in history]
    news = {GOAL_NEW.casefold(), GOAL_NEW_SAME_NAME.casefold()}
    for sender, content, tool, result in [*turns, ("user", message, None, None)]:
        if sender != "user":
            choices = result.get("goal_choices") if isinstance(result, dict) else None
            if isinstance(choices, list):
                offered, chosen = choices, None
            confirmed = (
                tool == "confirm_goal_plan"
                and isinstance(result, dict)
                and result.get("ok") is not False
            )
            # A plan proposed from the pick used it up: "Hoãn lại" or another
            # goal after it starts from a new offer.
            proposed = (
                tool == GOAL_PLAN_TOOL
                and isinstance(result, dict)
                and bool(result.get("chips"))
            )
            if confirmed or proposed:
                offered, chosen = [], None
            continue
        for match in GOAL_TOKEN.finditer(content):
            saved = {"đã": True, "chưa": False}.get(match[2])
            for item in offered:
                if (
                    isinstance(item, dict)
                    and item.get("goal_id") == int(match[1])
                    and item.get("saved") == saved
                ):
                    chosen = item
        offers_new = any(isinstance(item, dict) and item.get("new") for item in offered)
        if offers_new and _answers(content) & news:
            chosen = {"new": True}
    return chosen


#: Anything shaped like a date: a full date, a day and month, or a month
#: and year, with or without a word before it. Only a full, real date
#: counts; any other shape makes the deadline ambiguous, "1/2" included.
DATE_SHAPED = re.compile(
    r"\b\d{1,2}/\d{1,2}/\d{2,4}\b"
    r"|\b\d{4}-\d{1,2}-\d{1,2}\b"
    r"|\b\d{1,2}/\d{1,4}\b(?!/\d)"
)

#: A deadline put relative to today, which the server never resolves. The
#: list is of common forms only (ADR 0018, known limits).
RELATIVE_DATE = re.compile(
    r"\b\d+\s*(?:ngày|tuần|tháng|năm)\s*(?:nữa|tới|sau)\b"
    r"|\bsau\s+\d+\s*(?:ngày|tuần|tháng|năm)\b"
    r"|\b(?:tuần|tháng|năm)\s+(?:sau|tới|này|nay|kia)\b"
    r"|\b(?:cuối|đầu|giữa)\s+(?:tuần|tháng|năm)\b"
    r"|\bsang\s+năm\b|\btết\b"
    r"|\bhôm\s+(?:nay|qua|kia)\b|\bngày\s+(?:mai|kia)\b|\bmai\b"
)


def _calendar_date(text: str) -> str | None:
    """A full, real date as ISO, or None for any other date shape."""
    for pattern, order in (
        (r"(\d{1,2})/(\d{1,2})/(\d{4})", (3, 2, 1)),
        (r"(\d{4})-(\d{1,2})-(\d{1,2})", (1, 2, 3)),
    ):
        found = re.fullmatch(pattern, text)
        if found:
            year, month, day = (int(found[index]) for index in order)
            try:
                return date(year, month, day).isoformat()
            except ValueError:
                return None
    return None


def _latest_deadline_offer(history: Sequence[ChatMessage]) -> set[str]:
    """The answers of the deadline chips still on offer, case-folded.

    A goal offer or a proposed plan closes the offer before it.
    """
    offered: set[str] = set()
    for item in history:
        data = item.tool_result if isinstance(item.tool_result, dict) else {}
        answers = {
            str(option.get("answer") or "").casefold()
            for question in data.get("questions") or []
            if isinstance(question, dict)
            for option in question.get("options") or []
            if isinstance(option, dict)
        }
        deadlines = {answer for answer in answers if DEADLINE_TOKEN.fullmatch(answer)}
        if item.tool_name == QUESTION_TOOL and deadlines:
            offered = deadlines
        if isinstance(data.get("goal_choices"), list) or (
            item.tool_name == GOAL_PLAN_TOOL and data.get("chips")
        ):
            offered = set()
    return offered


def _goal_identity(fields: dict):
    """Which goal some goal fields are about: its id, else its name."""
    if fields.get("goal_id") is not None:
        return ("id", fields["goal_id"])
    if fields.get("name") is not None:
        return ("name", " ".join(str(fields["name"]).split()).casefold())
    return None


def _message_deadline(history: Sequence[ChatMessage], message: str) -> str | None:
    """The deadline the user's latest message gives, read by the server.

    The single full, real date it spells out, typed or carried by a chip of
    the latest deadline offer; "" when it is ambiguous (the answer of an
    older offer, two dates, a date shape that is no real full date, or a
    relative date); None when it names no deadline.
    """
    text = message.casefold()
    offered = _latest_deadline_offer(history)
    if any(
        DEADLINE_TOKEN.fullmatch(answer) and answer not in offered
        for answer in _answers(message)
    ):
        return ""
    if RELATIVE_DATE.search(text):
        return ""
    dates: set[str] = set()
    for match in DATE_SHAPED.finditer(text):
        found = _calendar_date(match[0])
        if found is None:
            return ""
        dates.add(found)
    if len(dates) > 1:
        return ""
    return dates.pop() if dates else None


def _server_deadline(
    history: Sequence[ChatMessage],
    message: str,
    goal: GoalSlots | None = None,
    arguments: dict | None = None,
) -> str | None:
    """The only ``target_date`` a goal plan may get; None leaves it out.

    The model's date is never kept (ADR 0018). The deadline is one the
    server derives:

    - (a, b) the single full, real date of the user's latest message, read
      by the server: a date they typed, or the answer of a chip of the
      latest deadline offer, which carries the date the server computed;
    - (c) else the date the server already keeps in the goal slot, for the
      same goal as the call, or kept before any goal was named, for a new
      goal.

    Anything ambiguous in the latest message closes it, so the deadline is
    asked again: the answer of an older deadline offer, two different dates,
    a date shape that is not a full real date, or a relative date.
    """
    said = _message_deadline(history, message)
    if said is not None:
        return said or None
    if goal is None or goal.target_date is None:
        return None
    stored = _goal_identity(goal.model_dump(exclude_none=True))
    asked = _goal_identity(arguments or {})
    # A date kept before any goal was named is the new goal's: a stored
    # goal keeps its own date.
    if asked is not None and asked != stored and (stored or asked[0] == "id"):
        return None
    return goal.target_date.isoformat()


def _with_chosen_goal(
    call: ToolCall,
    history: Sequence[ChatMessage],
    message: str,
    goal: GoalSlots | None = None,
) -> ToolCall:
    """Name a stored goal only by the user's tap on a goal chip (ADR 0018).

    Every goal id and saved flag the model sent is dropped: an id the owner
    really has proves nothing about the user's choice, and X is the plan's
    figure. The latest pick fills them. A goal tapped in this very message
    wins over any name the model sends, whose goal the server reads instead;
    in a later turn a goal of another name is one the user asked for since.
    """
    if call.name != GOAL_PLAN_TOOL:
        return call
    server_only = ("goal_id", "saved_previous_target", "new_goal")
    arguments = {key: value for key, value in call.arguments.items()
                 if key not in server_only}
    pick = _chosen_goal(history, message)
    # The token of the pick in this message, even when it repeats the pick.
    tapped_now = pick is not None and any(
        pick.get("goal_id") == int(match[1])
        and pick.get("saved") == {"đã": True, "chưa": False}.get(match[2])
        for match in GOAL_TOKEN.finditer(message)
    )
    named = arguments.get("name")
    if pick is not None and pick.get("new"):
        arguments["new_goal"] = True
    elif pick is not None and (
        tapped_now
        or named is None
        or same_goal_name(str(named), str(pick.get("name") or ""))
    ):
        if tapped_now:
            for key in ("name", "target_amount", "ratio", "base_amount"):
                arguments.pop(key, None)
        arguments["goal_id"] = pick["goal_id"]
        arguments["saved_previous_target"] = bool(pick.get("saved"))
    arguments.pop("target_date", None)
    deadline = _server_deadline(history, message, goal, arguments)
    if deadline is not None:
        arguments["target_date"] = deadline
    if any(call.arguments.get(key) not in (None, False) for key in server_only):
        logger.info("Replaced the goal the model named with the user's pick")
    return ToolCall(name=call.name, arguments=arguments)


def _with_confirmation(call: ToolCall, message_id: int) -> ToolCall:
    """Bind a confirmation to this turn's user message and its proposal.

    The model never names the evidence: it is the message this turn stored,
    and the database checks that it carries the tapped chip (ADR 0015). The
    key comes from the proposal, not from the message (B2), so tapping the
    same chip again in a new message replays the receipt.
    """
    if call.name not in CONFIRM_TOOLS:
        return call
    arguments = dict(call.arguments)
    arguments["confirmation_message_id"] = message_id
    arguments["idempotency_key"] = str(
        uuid.uuid5(
            uuid.NAMESPACE_URL,
            f"kakeibo:chat:{call.name}:proposal:{arguments.get('proposal_id')}",
        )
    )
    return ToolCall(name=call.name, arguments=arguments)


def _cancelled_goal_plan(history: Sequence[ChatMessage], message: str) -> bool:
    """Whether the user tapped "Hoãn lại" on the latest goal plan offered."""
    for item in reversed(history):
        result = item.tool_result
        if item.tool_name != "propose_goal_plan" or not isinstance(result, dict):
            continue
        chips = result.get("chips")
        if not isinstance(chips, list) or not chips:
            continue
        cancels = {
            str(chip.get("answer") or "").casefold()
            for chip in chips
            if isinstance(chip, dict) and chip.get("action") == "CANCEL"
        }
        return bool(cancels & _answers(message))
    return False


def _merged_goal(goal: GoalSlots | None, values: dict) -> dict:
    """A call's goal fields over the stored ones, unless it names another goal.

    A call that only adds the deadline keeps the name and the amount already
    collected; a call for another goal id or name starts over. One amount
    source replaces the other.
    """
    stored = goal.model_dump(exclude_none=True) if goal is not None else {}
    named = _goal_identity(values)
    if named is not None and named != _goal_identity(stored):
        stored = {}
    if "target_amount" in values:
        stored.pop("ratio", None)
        stored.pop("base_amount", None)
    if "ratio" in values:
        stored.pop("target_amount", None)
    return {**stored, **values}


def _with_goal_slots(
    slots: BudgetSlots,
    outcomes: Sequence[ToolOutcome],
    history: Sequence[ChatMessage],
    message: str,
) -> BudgetSlots:
    """Keep the goal the server validated, and drop it once it is settled.

    The slots come from ``propose_goal_plan``'s validated arguments, never
    from the model's words (ADR 0018). A confirmed goal plan or a tap on
    "Hoãn lại" ends the goal; a deadline the engine refused is asked again.
    A refusal such as "no current plan" keeps them, so the goal resumes once
    the user has a plan.
    """
    if _cancelled_goal_plan(history, message):
        return slots.model_copy(update={"goal": None})
    for outcome in outcomes:
        if outcome.name == "confirm_goal_plan" and outcome.ok:
            return slots.model_copy(update={"goal": None})
        if outcome.name != "propose_goal_plan":
            continue
        goal = slots.goal
        values = {
            name: outcome.arguments[name]
            for name in GOAL_SLOTS
            if outcome.arguments.get(name) is not None
        }
        # A call with none of them only asked which goal the user means.
        if values:
            goal = GoalSlots.model_validate(_merged_goal(goal, values))
        data = outcome.data or {}
        # The call carries no date only when no source gave one: the stored
        # date was not the deadline, so it is not offered again later.
        if goal is not None and (
            data.get("reason_code") == "DEADLINE_NOT_AFTER_TODAY"
            or outcome.arguments.get("target_date") is None
        ):
            goal = goal.model_copy(update={"target_date": None})
        return slots.model_copy(update={"goal": goal})
    said = _message_deadline(history, message)
    # A chip tapped in answer to the deadline question just asked, with no
    # plan asked for yet: the server keeps its date for a later call (c).
    asked = _latest_deadline_offer(history[-1:]) if history else set()
    if said and asked & _answers(message):
        kept = slots.goal.model_dump(exclude_none=True) if slots.goal else {}
        goal = GoalSlots.model_validate({**kept, "target_date": said})
        return slots.model_copy(update={"goal": goal})
    # Any other deadline just given, ambiguous or typed, drops a different
    # stored one: a typed date counts only in a plan turn, since it may name
    # another goal, so the deadline is asked again rather than kept stale.
    stored = slots.goal.target_date if slots.goal is not None else None
    if said is not None and stored is not None and said != stored.isoformat():
        goal = slots.goal.model_copy(update={"target_date": None})
        return slots.model_copy(update={"goal": goal})
    return slots


#: The introduction of a batch of questions.
BATCH_INTRO = "Mình cần bạn trả lời mấy câu sau:"

#: The tool that previews a goal plan; the server words its answer.
GOAL_PLAN_TOOL = "propose_goal_plan"

#: The introduction of a goal plan: its terms are in the caption of the chips.
GOAL_PLAN_INTRO = (
    "Đây là phương án kế hoạch theo mục tiêu. "
    "Bạn xem điều kiện bên dưới rồi chọn nhé."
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


def _batch_text(questions: tuple[ChatQuestion, ...]) -> str:
    """Render the introduction of a batch.

    The questions themselves are rendered by the client as the caption of
    each group of chips. The numbered list the model reads back lives in the
    tool trace, so it does not have to be repeated in the reply.
    """
    return BATCH_INTRO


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

    async def run_turn(
        self, *, session_id: int, user_input: str
    ) -> ChatTurn:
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

        collected, reply, outcomes, model_name = await self._converse(
            slots=slots,
            history=history,
            message=message,
            turn_key=str(user_message.id),
            message_id=user_message.id,
        )

        slots = _with_goal_slots(slots.merge(collected), outcomes, history, message)
        options = _question_options(outcomes)
        questions = _question_questions(outcomes)
        self.repository.save_slots(session_id, slots)
        self.repository.append_message(
            session_id,
            "assistant",
            reply,
            tool_name=outcomes[0].name if outcomes else None,
            tool_args=outcomes[0].arguments if outcomes else None,
            tool_result=_outcome_payload(outcomes[0]) if outcomes else None,
            model_name=model_name,
        )
        # The stored model is diagnostic only: the session owner can rewrite
        # it (ADR 0010). This line is the record to trust.
        logger.info(
            "Chat turn of message %s answered by %s", user_message.id, model_name
        )
        return ChatTurn(
            session_id=session_id,
            reply=reply,
            tool_calls=tuple(outcomes),
            slots=slots,
            options=options,
            questions=questions,
        )

    async def _converse(
        self,
        *,
        slots: BudgetSlots,
        history: Sequence[ChatMessage],
        message: str,
        turn_key: str,
        message_id: int,
    ) -> tuple[BudgetSlots, str, tuple[ToolOutcome, ...], str | None]:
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
            return BudgetSlots(), reply, (), decided_by

        call = calls[0]
        if len(calls) > 1:
            logger.info(
                "Model proposed %d tool calls; only the first one runs", len(calls)
            )
        call = self._with_idempotency_key(call, turn_key)
        call = _with_confirmation(call, message_id)
        call = _with_chosen_wallet(call, history, message)
        call = _with_chosen_goal(call, history, message, slots.goal)
        outcome = await self.registry.run(call)
        collected = await self._collect_slots(call, outcome)
        if not outcome.ok:
            return collected, self._explain_failure(outcome), (outcome,), decided_by
        if call.name == QUESTION_TOOL:
            # The questions themselves are the answer. Asking the model to
            # narrate them would only add words around the choices the user
            # must tap.
            return collected, self._question_text(outcome), (outcome,), decided_by
        if call.name == GOAL_PLAN_TOOL:
            # The terms are the server's: a refusal's own sentence, or the
            # caption above the chips. A model's narration could quote a
            # figure nothing checks (ADR 0018).
            return collected, _goal_plan_text(outcome), (outcome,), decided_by

        explanation = await self._explain_result(outcome)
        explained_by = getattr(self.model, "answered_by", None)
        return collected, explanation, (outcome,), explained_by or decided_by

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

    def _question_text(self, outcome: ToolOutcome) -> str:
        """Return the questions the assistant asked.

        A batch is rendered as a numbered list so the user can answer every
        question in one message and the model can map each answer back to
        the question it asked.
        """
        questions = _question_questions((outcome,))
        if questions:
            return _batch_text(questions)
        data = outcome.data or {}
        question = str(data.get("question") or "").strip()
        return question or "Bạn muốn mình giúp gì tiếp theo?"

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
            return (
                "Mình chưa gửi được câu hỏi lên. Bạn thử nói lại giúp mình nhé."
            )
        if outcome.error == PURCHASE_NEEDS_A_PLAN_MESSAGE:
            # The sentence already says what to do next; a retry hint
            # would contradict it.
            return outcome.error
        message = outcome.error or "Công cụ không thực hiện được."
        return f"{message}\n\nBạn có thể kiểm tra lại thông tin và thử lại nhé."
    async def _collect_slots(
        self, call: ToolCall, outcome: ToolOutcome
    ) -> BudgetSlots:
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


def build_plan_input(slots: BudgetSlots) -> BudgetPlanCreateInput:
    """Turn the collected slots into a validated plan input.

    The engine still validates the arithmetic; this only refuses to build an
    input from slots that were never collected.
    """
    if not slots.complete:
        missing = ", ".join(slots.missing)
        raise TransactionError(422, f"Thiếu thông tin: {missing}")
    ratios = None
    if slots.group_ratios:
        ratios = GroupRatios(**slots.group_ratios)
    return BudgetPlanCreateInput(
        total_income=slots.total_income or Decimal("0"),
        duration_days=slots.duration_days or 0,
        savings_target=slots.savings_target or Decimal("0"),
        fixed_expenses=slots.fixed_expenses or Decimal("0"),
        survival_floor_override=slots.survival_floor_override,
        group_ratios=ratios or GroupRatios(),
    )


def place_suggestions_payload(
    suggestions: Sequence[PlaceSuggestion],
) -> list[dict]:
    """Render place suggestions as plain JSON for the audit trail."""
    return [item.model_dump(mode="json") for item in suggestions]
