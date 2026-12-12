"""Resolve wallet, goal and proposal choices from the user's own messages."""

import logging
import re
import uuid
from collections.abc import Sequence
from datetime import date

from app.domain.chat import (
    CONFIRM_TOOLS,
    DEADLINE_TOKEN,
    GOAL_NEW,
    GOAL_NEW_SAME_NAME,
    GOAL_SLOTS,
    GOAL_TOKEN,
    QUESTION_TOOL,
    WALLET_TOOLS,
    BudgetSlots,
    ChatMessage,
    GoalSlots,
    ToolCall,
    ToolOutcome,
    same_goal_name,
    wallet_answer,
)

logger = logging.getLogger(__name__)
GOAL_PLAN_TOOL = "propose_goal_plan"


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


def with_chosen_wallet(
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
    arguments = {
        key: value for key, value in call.arguments.items() if key != "account_id"
    }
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
    turns = [
        (item.sender, item.content, item.tool_name, item.tool_result)
        for item in history
    ]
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


def with_chosen_goal(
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
    arguments = {
        key: value for key, value in call.arguments.items() if key not in server_only
    }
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


def with_confirmation(call: ToolCall, message_id: int) -> ToolCall:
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


def with_goal_slots(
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
