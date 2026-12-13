"""Domain contracts for the conversational assistant.

The assistant talks to the user and calls tools. It never computes money:
every figure it repeats comes from a deterministic tool result (ADR 0009).
This module holds the value objects, the slot rules and the ports that the
application layer needs, so the language model stays outside the domain.
"""

import calendar
import re
from collections.abc import Sequence
from datetime import date, datetime
from decimal import Decimal
from typing import Literal, Protocol

from pydantic import BaseModel, ConfigDict, Field, model_validator

#: Slots the assistant must collect before it may build a plan.
REQUIRED_SLOTS: tuple[str, ...] = (
    "total_income",
    "duration_days",
    "savings_target",
    "fixed_expenses",
)

#: Slots the assistant may collect, but never has to.
OPTIONAL_SLOTS: tuple[str, ...] = (
    "survival_floor_override",
    "group_ratios",
)

#: Every slot name the assistant may store.
KNOWN_SLOTS: tuple[str, ...] = REQUIRED_SLOTS + OPTIONAL_SLOTS

Sender = Literal["user", "assistant", "system"]


class ChatError(Exception):
    """An assistant failure with an actionable status and message."""

    def __init__(self, status: int, message: str, *, code: str | None = None):
        super().__init__(message)
        self.status = status
        self.message = message
        self.code = code


class ChatUnavailable(ChatError):
    """The conversational provider is not configured or temporarily unreachable.

    It is a `ChatError` so the API answers with a 503 and an actionable
    Vietnamese message instead of an opaque 500. The code tells the client
    whether the assistant is missing its key or merely busy.
    """

    def __init__(
        self, message: str, *, code: str = "not_configured", status: int = 503
    ) -> None:
        super().__init__(status, message, code=code)


class GoalSlots(BaseModel):
    """The goal the last goal plan call carried, as the server validated it.

    Only the server writes these, from the arguments of ``propose_goal_plan``
    (ADR 0018): the model never reports a slot. The fields are those of the
    tool, so the next call can send them back unchanged.
    """

    model_config = ConfigDict(extra="forbid")

    goal_id: int | None = Field(default=None, gt=0)
    name: str | None = Field(default=None, min_length=1, max_length=500)
    target_amount: Decimal | None = Field(
        default=None, gt=0, max_digits=15, decimal_places=2
    )
    ratio: float | None = Field(default=None, gt=0, le=1)
    base_amount: Decimal | None = Field(
        default=None, gt=0, max_digits=15, decimal_places=2
    )
    target_date: date | None = None


#: The arguments of ``propose_goal_plan`` kept as goal slots.
GOAL_SLOTS: tuple[str, ...] = tuple(GoalSlots.model_fields)


class BudgetSlots(BaseModel):
    """The plan inputs collected so far, stored server-side.

    Every field is optional: the assistant asks for the missing ones. The
    values are the raw user-provided numbers; the deterministic engine
    validates them when the plan is created.
    """

    model_config = ConfigDict(extra="forbid")

    total_income: Decimal | None = Field(
        default=None, ge=0, max_digits=15, decimal_places=2
    )
    duration_days: int | None = Field(default=None, ge=1, le=365)
    savings_target: Decimal | None = Field(
        default=None, ge=0, max_digits=15, decimal_places=2
    )
    fixed_expenses: Decimal | None = Field(
        default=None, ge=0, max_digits=15, decimal_places=2
    )
    survival_floor_override: Decimal | None = Field(
        default=None, ge=0, max_digits=15, decimal_places=2
    )
    group_ratios: dict[str, int] | None = None
    #: The goal flow's slots, apart from the plan's (ADR 0018).
    goal: GoalSlots | None = None

    @model_validator(mode="after")
    def validate_ratios(self):
        if self.group_ratios is None:
            return self
        if set(self.group_ratios) != {"food", "transport", "lifestyle"}:
            raise ValueError("Group ratios must cover food, transport and lifestyle")
        if sum(self.group_ratios.values()) != 100:
            raise ValueError("Group ratios must add up to 100")
        return self

    def merge(self, other: "BudgetSlots") -> "BudgetSlots":
        """Overlay the newly collected values on top of the stored ones.

        A `None` in `other` never erases a value that was already collected:
        the assistant must not ask the same question twice.
        """
        updates = {
            name: value
            for name in KNOWN_SLOTS
            if (value := getattr(other, name, None)) is not None
        }
        return self.model_copy(update=updates)

    def to_payload(self) -> dict:
        """Drop the unset slots so the stored JSON stays small and clear."""
        return self.model_dump(exclude_none=True, mode="json")


class ChatSession(BaseModel):
    """A conversation between the user and the assistant."""

    model_config = ConfigDict(extra="forbid")

    id: int
    title: str = "Cuộc trò chuyện tư vấn"
    slots: BudgetSlots = Field(default_factory=BudgetSlots)
    created_at: str | None = None
    updated_at: str | None = None
    #: The start of the user's first message, set only when sessions are
    #: listed, so the list can tell the conversations apart.
    preview: str | None = None


#: How many options one question may offer.
#:
#: Five is the limit because the client labels the choices with the letters
#: A to E. The model sometimes offers one choice too many, so the tool trims
#: the surplus instead of refusing the whole batch.
MAX_QUESTION_OPTIONS = 5

#: How many questions one assistant turn may carry.
MAX_QUESTIONS_PER_BATCH = 5

#: The tool the assistant uses to ask a multiple-choice question.
QUESTION_TOOL = "ask_user_question"

#: The tools whose result may carry chips: the question tool, and the
#: proposal tools, which offer the owner's wallets (ADR 0014) and the options
#: of a stored proposal (ADR 0015, ADR 0018).
CHOICE_TOOLS = frozenset({QUESTION_TOOL, "propose_rebalance", "propose_goal_plan"})

#: The budget tools whose account_id must be a wallet the user picked.
WALLET_TOOLS = frozenset({"propose_rebalance"})

#: The tools that apply a stored proposal the user tapped.
CONFIRM_TOOLS = frozenset({"confirm_and_rebalance_budget", "confirm_goal_plan"})


def wallet_answer(name: str, account_id: int) -> str:
    """What a wallet chip sends back when the user taps it."""
    return f"Dùng ví {name} (mã ví {account_id})"


#: The chip that starts a new goal instead of a stored one.
GOAL_NEW = "Tạo mục tiêu mới"

#: The same, when a goal in progress already has the name the user gave.
GOAL_NEW_SAME_NAME = "Tạo mục tiêu mới cùng tên"

#: The evidence of a goal chip in the user's message: the goal and, for the
#: goal the current plan names, whether its savings were set aside.
GOAL_TOKEN = re.compile(r"\(mã mục tiêu (\d+)(?:, (đã|chưa) để dành)?\)")


def goal_answer(name: str, goal_id: int, saved: bool | None) -> str:
    """What a goal chip sends back when the user taps it."""
    if saved is None:
        return f"Dùng mục tiêu {name[:60]} (mã mục tiêu {goal_id})"
    state = "đã" if saved else "chưa"
    return f"Tiếp tục mục tiêu {name[:60]} (mã mục tiêu {goal_id}, {state} để dành)"


def same_goal_name(first: str, second: str) -> bool:
    """Two goal names a user would call the same: case and spacing aside."""
    return " ".join(first.split()).casefold() == " ".join(second.split()).casefold()


def months_later(day: date, months: int) -> date:
    """The same day ``months`` calendar months on, or that month's last day."""
    index = day.month - 1 + months
    year, month = day.year + index // 12, index % 12 + 1
    return date(year, month, min(day.day, calendar.monthrange(year, month)[1]))


def deadline_label(months: int, deadline: date) -> str:
    """The deadline chip a goal's question shows; the server wrote the date."""
    return f"{months} tháng ({deadline:%d/%m/%Y})"


def deadline_answer(deadline: date) -> str:
    """What a deadline chip sends back: the date the model copies verbatim."""
    return f"Hạn {deadline:%d/%m/%Y} ({deadline.isoformat()})"


#: A deadline chip's answer, case-folded, with the date it carries.
DEADLINE_TOKEN = re.compile(r"hạn \d{2}/\d{2}/\d{4} \((\d{4}-\d{2}-\d{2})\)")


def proposal_answer(label: str, proposal_id: str, option_id: str) -> str:
    """What an apply chip sends back; the database looks for this token
    in the user's message as evidence of the tap (ADR 0015)."""
    return f"{label} (mã đề xuất {proposal_id}/{option_id})"


class ChatQuestionOption(BaseModel):
    """One choice offered with a question.

    An option is either a plain label or a label with a figure the server
    computed from a ratio of a figure the user already gave. The model never
    produces the figure itself: it proposes a ratio and the server multiplies
    it (ADR 0009).
    """

    model_config = ConfigDict(extra="forbid")

    label: str = Field(min_length=1, max_length=200)
    amount: str | None = None
    exclusive: bool = False
    answer: str = ""


class ChatQuestion(BaseModel):
    """One question of a batch, with the choices offered for it."""

    model_config = ConfigDict(extra="forbid")

    question: str = Field(min_length=1, max_length=500)
    options: tuple[ChatQuestionOption, ...] = ()
    multi_select: bool = False


class ChatMessage(BaseModel):
    """One message in a conversation."""

    model_config = ConfigDict(extra="forbid")

    id: int
    session_id: int
    sender: Sender
    content: str
    tool_name: str | None = None
    tool_args: dict | None = None
    tool_result: dict | None = None
    created_at: str | None = None
    options: tuple[str, ...] = ()
    questions: tuple[ChatQuestion, ...] = ()


class ToolCall(BaseModel):
    """A tool invocation proposed by the language model.

    The arguments are unvalidated here. The registry validates them before
    any service runs, so a malformed call never reaches the database.
    """

    model_config = ConfigDict(extra="forbid")

    name: str
    arguments: dict = Field(default_factory=dict)


class ToolOutcome(BaseModel):
    """The result of one tool invocation."""

    model_config = ConfigDict(extra="forbid")

    name: str
    ok: bool
    data: dict = Field(default_factory=dict)
    arguments: dict = Field(default_factory=dict)
    error: str | None = None
    error_code: str | None = None


class PlaceSuggestion(BaseModel):
    """One nearby place, filtered by rating, price level and open state."""

    model_config = ConfigDict(extra="forbid")

    name: str
    rating: float | None = None
    price_level: int | None = None
    open_now: bool | None = None
    address: str | None = None
    google_maps_uri: str | None = None


#: Groups of three may be split by a dot, a comma or a space: 1 200 000.
# At most seven groups: a bound that keeps a long chain of digits linear.
_NUMBER = r"\d+(?:[.,\u00a0\u202f\u2009 ]\d{3}){0,6}(?:[.,]\d+)?"
_RANGE = r"\s?(?:-|–|—|~|to|đến|tới)\s?"
_SCALE = r"k|m|b|mn|bn|tr|triệu|nghìn|tỷ|million|thousand|billion"
#: After a symbol a number may lose its leading zero ($.50) or carry a scale.
_SCALED = rf"(?:{_NUMBER}|\.\d+)(?:\s?(?:{_SCALE})(?!\w))?"
_CODES = (
    r"usd|eur|jpy|krw|thb|sgd|gbp|cny|aud|myr|twd|hkd|cad|chf|nzd|idr|inr|php"
    r"|rm|rp|vn[dđ]"
)
#: A dollar sign may follow up to three letters: US$, S$, HK$, NT$.
_SYMBOLS = r"[a-z]{0,3}\$|€|£|¥|₩|฿|₫"
_WORDS = (
    r"đồng|dong|đô la|đô|dollars?|euros?|yen|yên|baht|bạt|won|nhân dân tệ|tệ"
    r"|ringgit|rupiah|pesos?|do la|do"
)
_UNITS = (
    rf"(?:tr|k)\d{{1,3}}|₫|{_WORDS}|đ|d|{_CODES}|triệu|trieu|tr|nghìn|nghin"
    r"|ngàn|ngan|tỷ|tỉ|ty|ti|củ|cu|k|million|thousand|billion|[$€£¥₩฿]"
)
#: An amount of money: a number with a Vietnamese unit (marked or not), a
#: currency word, symbol or code, alone or as a range. Dates, nights and
#: people are not. A symbol may lead a range ($30–400) and carry a scale
#: ($300k, $1.5M); any other word after it is not part of the amount.
MONEY = re.compile(
    rf"(?<![\w$€£¥₩฿₫])(?:(?:{_SYMBOLS}|{_CODES})\s?{_SCALED}"
    rf"(?:{_RANGE}(?:{_SYMBOLS}|{_CODES})?\s?{_SCALED})?"
    rf"|{_NUMBER}(?:{_RANGE}{_NUMBER})?\s?(?:{_UNITS}))(?!\w)",
    re.IGNORECASE,
)


def money_spans(text: str) -> list[tuple[int, int]]:
    """Where the text names an amount of money, as character spans."""
    return [match.span() for match in MONEY.finditer(text)]


class GroundedSource(BaseModel):
    """A web page a grounding support points to: its URL and its title."""

    model_config = ConfigDict(extra="forbid")

    url: str
    title: str


class GoalCostEstimate(BaseModel):
    """A Grounded Result kept as it came, with its sources (ADR 0018).

    No price is parsed out of `text`: the user reads it and types the goal
    amount. It lives only in the chat message's tool trace, stamped with the
    moment it was fetched.
    """

    model_config = ConfigDict(extra="forbid")

    text: str
    #: The Search Suggestions, HTML that the client must render as given.
    search_entry_point: str | None
    sources: tuple[GroundedSource, ...]
    fetched_at: datetime


class GoalCostUnavailable(Exception):
    """No grounded estimate to show; `reason` says why, without details."""

    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


class ChatTurn(BaseModel):
    """The outcome of one assistant turn."""

    model_config = ConfigDict(extra="forbid")

    session_id: int
    reply: str
    tool_calls: tuple[ToolOutcome, ...] = ()
    slots: BudgetSlots = Field(default_factory=BudgetSlots)
    created_at: str | None = None
    options: tuple[str, ...] = ()
    questions: tuple[ChatQuestion, ...] = ()


class ChatRepository(Protocol):
    """Persistence port for conversations and their collected slots."""

    def session(self, session_id: int) -> ChatSession: ...

    def list_sessions(self, limit: int, offset: int) -> dict: ...

    def create_session(self, title: str) -> ChatSession: ...

    def messages(self, session_id: int, limit: int) -> list[ChatMessage]: ...

    def append_message(
        self,
        session_id: int,
        sender: Sender,
        content: str,
        tool_name: str | None = None,
        tool_args: dict | None = None,
        tool_result: dict | None = None,
        model_name: str | None = None,
    ) -> ChatMessage: ...

    def save_slots(self, session_id: int, slots: BudgetSlots) -> None: ...


class PlacesSearch(Protocol):
    """Finds nearby places similar to what the user asked about."""

    @property
    def available(self) -> bool:
        """False when no provider is configured."""
        ...

    async def search(
        self,
        *,
        query: str,
        latitude: float,
        longitude: float,
        radius_m: int,
        max_price_level: int,
        min_rating: float,
    ) -> Sequence[PlaceSuggestion]: ...


class GoalCostSearch(Protocol):
    """Looks up what a goal may cost through grounded web search."""

    @property
    def available(self) -> bool:
        """False unless grounding is configured and switched on."""
        ...

    async def estimate(self, query: str) -> GoalCostEstimate:
        """Return the grounded result, or raise `GoalCostUnavailable`."""
        ...


class LanguageModel(Protocol):
    """The conversational tier: it talks and it calls tools, nothing else."""

    async def complete(
        self,
        *,
        system_prompt: str,
        user_input: str,
        slots: BudgetSlots,
        tools: Sequence[dict],
        history: Sequence[ChatMessage],
    ) -> tuple[str, tuple[ToolCall, ...]]:
        """Return the reply text and the tool calls the model proposed."""
        ...
