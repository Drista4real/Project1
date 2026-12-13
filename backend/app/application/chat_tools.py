"""Tool contract for the conversational assistant.

Five tools are exposed to the language model, plus one that only adds up the
amounts the user picked. They are described to the model as function
declarations, and each one has a Pydantic argument model that is
validated before any service runs. A tool never computes money: it delegates
to the deterministic budget services (ADR 0009).

The registry enforces the rules of `docs/DYNAMIC_BUDGET_SPEC.md` section 10:

1. Arguments are validated before the handler runs; a failure writes nothing.
2. Plan ownership comes from the server-side user id, never from the model.
3. A tool never computes money.
4. At most one tool call per turn.
5. A writing tool carries an idempotency key.
6. A writing tool carries the expected plan version.
"""

import re
import unicodedata
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from typing import Any, Literal
from uuid import UUID

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    ValidationError,
    field_validator,
    model_validator,
)
from pydantic.json_schema import SkipJsonSchema

from app.domain.budget_plan import GroupKey, PlanAllocation
from app.domain.chat import (
    MAX_QUESTION_OPTIONS,
    MAX_QUESTIONS_PER_BATCH,
    ToolCall,
    ToolOutcome,
    money_spans,
)

#: The tools the assistant may call.
TOOL_NAMES: tuple[str, ...] = (
    "create_budget_plan",
    "simulate_purchase_impact",
    "propose_rebalance",
    "search_nearby_similar_places",
    "confirm_and_rebalance_budget",
    "ask_user_question",
    "sum_amounts",
    "propose_goal_plan",
    "confirm_goal_plan",
    "estimate_goal_cost",
)

#: Tools that write finance data. Only these need an idempotency key.
#: propose_rebalance and propose_goal_plan write no finance data: their one
#: proposal row is not finance data and carries a key the server generates.
WRITING_TOOLS: frozenset[str] = frozenset(
    {"create_budget_plan", "confirm_and_rebalance_budget", "confirm_goal_plan"}
)


class CreateBudgetPlanArgs(BaseModel):
    """Arguments for `create_budget_plan`."""

    model_config = ConfigDict(extra="forbid")

    total_income: Decimal = Field(ge=0, max_digits=15, decimal_places=2)
    duration_days: int = Field(ge=1, le=365)
    savings_target: Decimal = Field(
        default=Decimal("0"), ge=0, max_digits=15, decimal_places=2
    )
    fixed_expenses: Decimal = Field(
        default=Decimal("0"), ge=0, max_digits=15, decimal_places=2
    )
    survival_floor_override: Decimal | None = Field(
        default=None, ge=0, max_digits=15, decimal_places=2
    )
    idempotency_key: str | None = Field(default=None, min_length=36, max_length=36)


#: Chosen by the server from the current plan: the model cannot know them.
_SERVER_CHOSEN = frozenset({"plan_id", "current_day"})


class _PurchaseArgs(BaseModel):
    """A purchase the model names; the server picks the plan and its day."""

    model_config = ConfigDict(extra="forbid")

    @model_validator(mode="before")
    @classmethod
    def ignore_server_chosen(cls, data: Any) -> Any:
        """Drop a plan id or day the model still sends, so it changes nothing."""
        if isinstance(data, dict):
            return {
                key: value for key, value in data.items() if key not in _SERVER_CHOSEN
            }
        return data


class SimulatePurchaseImpactArgs(_PurchaseArgs):
    """Arguments for `simulate_purchase_impact`."""

    item_name: str = Field(min_length=1, max_length=200)
    price: Decimal = Field(gt=0, max_digits=15, decimal_places=2)
    group_key: GroupKey = "lifestyle"
    category: str | None = Field(default=None, max_length=120)


class ProposeRebalanceArgs(_PurchaseArgs):
    """Arguments for `propose_rebalance`.

    No plan, day, allocation or figure besides the price: the server reads them.
    """

    item_name: str = Field(min_length=1, max_length=200)
    price: Decimal = Field(gt=0, max_digits=15, decimal_places=2)
    group_key: GroupKey = "lifestyle"
    account_id: int | None = Field(default=None, gt=0)
    category_id: int | None = Field(default=None, gt=0)


class SearchNearbySimilarPlacesArgs(BaseModel):
    """Arguments for `search_nearby_similar_places`."""

    model_config = ConfigDict(extra="forbid")

    query: str = Field(min_length=1, max_length=200)
    latitude: float = Field(ge=-90, le=90)
    longitude: float = Field(ge=-180, le=180)
    radius_m: int = Field(default=1500, ge=100, le=5000)
    max_price_level: int = Field(default=2, ge=0, le=4)
    min_rating: float = Field(default=4.2, ge=0, le=5)


class ConfirmRebalanceArgs(BaseModel):
    """Arguments for `confirm_and_rebalance_budget` (ADR 0015).

    Only a stored proposal and the option the user tapped: no price, wallet
    or allocation, which the database reads and recomputes itself. The
    server, never the model, fills the message that carries the tap and the
    key.
    """

    model_config = ConfigDict(extra="forbid")

    proposal_id: str = Field(min_length=36, max_length=36)
    #: Only an apply option: postponing writes nothing.
    option_id: Literal["APPLY", "APPLY_BELOW_FLOOR"]
    confirmation_message_id: int | None = Field(default=None, gt=0)
    idempotency_key: str | None = Field(default=None, min_length=36, max_length=36)

    @field_validator("proposal_id")
    @classmethod
    def validate_proposal_id(cls, value: str) -> str:
        """A proposal id is a UUID the tool result gave."""
        UUID(value)
        return value


class ConfirmGoalPlanArgs(ConfirmRebalanceArgs):
    """Arguments for `confirm_goal_plan` (ADR 0018).

    The same as the purchase's: a stored proposal and the option tapped.
    The database reads the goal, R and the plan and recomputes the review.
    """


def ratio_amount(base_amount: Decimal, ratio: float) -> Decimal:
    """``ratio × base_amount`` to the cent: the server's figure (ADR 0010)."""
    return (base_amount * Decimal(str(ratio))).quantize(Decimal("0.01"))


class ProposeGoalPlanArgs(BaseModel):
    """Arguments for `propose_goal_plan` (ADR 0018).

    No plan, R or figure of the plan: the server reads the current plan. A
    stored goal is named by its id; the server reads its name, amounts and
    date. A new goal's amount has one source: the amount the user typed, or
    a ratio of a figure the user gave, which the server multiplies.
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
    #: YYYY-MM-DD; a string, since the Gemini dialect has no date format.
    target_date: str | None = Field(default=None, min_length=10, max_length=10)
    #: The user said they set aside the current plan's savings for this goal.
    saved_previous_target: bool = False
    #: The user tapped "Tạo mục tiêu mới": the chat service sets it from the
    #: tap, never the model, so the goal chips are not offered again.
    new_goal: SkipJsonSchema[bool] = False

    @field_validator("name")
    @classmethod
    def clean_name(cls, value: str | None) -> str | None:
        """A name the user cannot read is no name."""
        if value is None:
            return None
        if not value.strip():
            raise ValueError("A goal name cannot be blank")
        return value.strip()

    @field_validator("target_date")
    @classmethod
    def validate_target_date(cls, value: str | None) -> str | None:
        """A calendar date written YYYY-MM-DD."""
        if value is not None and (
            len(value) != 10 or value[4] != "-" or value[7] != "-"
        ):
            raise ValueError("target_date must be YYYY-MM-DD")
        if value is not None:
            date.fromisoformat(value)
        return value

    @model_validator(mode="after")
    def validate_amount_source(self):
        """At most one amount source, and exactly one for a new goal.

        A call that names no goal at all asks which goal the user means: the
        tool answers with the goal chips (ADR 0018).
        """
        if (self.ratio is None) != (self.base_amount is None):
            raise ValueError("A ratio needs its base amount")
        if self.target_amount is not None and self.ratio is not None:
            raise ValueError("Give target_amount or ratio with base_amount, not both")
        describes_a_new_goal = (
            self.name is not None
            or self.target_amount is not None
            or self.ratio is not None
        )
        if self.goal_id is None and describes_a_new_goal:
            if self.name is None:
                raise ValueError("A new goal needs a name")
            if self.target_amount is None and self.ratio is None:
                raise ValueError(
                    "A new goal needs target_amount, or ratio with base_amount"
                )
        if self.amount is not None and self.amount <= 0:
            raise ValueError("The goal amount must be at least 0.01")
        return self

    @property
    def amount(self) -> Decimal | None:
        """The goal amount: typed, or computed from the ratio."""
        if self.ratio is not None and self.base_amount is not None:
            return ratio_amount(self.base_amount, self.ratio)
        return self.target_amount

    @property
    def deadline(self) -> date | None:
        """The target date as a date."""
        return date.fromisoformat(self.target_date) if self.target_date else None


class QuestionOptionArgs(BaseModel):
    """One choice offered with a question.

    A figure is never typed by the model. The model proposes a `ratio` of a
    `base_amount` the user already gave, and the server multiplies them, so
    the amount on the chip is computed deterministically (ADR 0009).
    """

    model_config = ConfigDict(extra="forbid")

    label: str = Field(min_length=1, max_length=200)
    ratio: float | None = Field(default=None, ge=0, le=1)
    base_amount: Decimal | None = Field(
        default=None, ge=0, max_digits=15, decimal_places=2
    )
    exclusive: bool = False
    #: A goal's deadline this many calendar months from today in Vietnam; the
    #: server computes the date and writes the chip (ADR 0018).
    months_ahead: int | None = Field(default=None, ge=1, le=60)

    @model_validator(mode="after")
    def validate_ratio(self):
        """A ratio only counts when the base figure is there too."""
        if (self.ratio is None) != (self.base_amount is None):
            raise ValueError("A ratio needs its base amount")
        if self.months_ahead is not None and self.ratio is not None:
            raise ValueError("An option is a deadline or an amount, not both")
        return self


class QuestionArgs(BaseModel):
    """One question of a batch, with the choices offered for it."""

    model_config = ConfigDict(extra="forbid")

    question: str = Field(min_length=1, max_length=500)
    options: list[QuestionOptionArgs]
    multi_select: bool = False

    @field_validator("options")
    @classmethod
    def clean_options(
        cls, values: list[QuestionOptionArgs]
    ) -> list[QuestionOptionArgs]:
        """Make the options renderable.

        A label the user cannot read is dropped, and a question with more
        choices than the client can label is trimmed instead of refused: one
        choice too many must not cost the user the whole batch of questions.
        """
        cleaned = [item.model_copy(update={"label": item.label.strip()[:200]})
                   for item in values]
        cleaned = [item for item in cleaned if item.label]
        if len(cleaned) <= MAX_QUESTION_OPTIONS:
            return cleaned
        kept = cleaned[:MAX_QUESTION_OPTIONS]
        surplus = cleaned[MAX_QUESTION_OPTIONS:]
        # An exclusive answer is the one the user needs to see, so it survives
        # the trim even when the model listed it last.
        survivor = next((item for item in surplus if item.exclusive), None)
        if survivor is None:
            return kept
        for index in range(len(kept) - 1, -1, -1):
            if not kept[index].exclusive:
                kept[index] = survivor
                break
        return kept


class AskUserQuestionArgs(BaseModel):
    """Arguments for `ask_user_question`.

    The assistant asks a batch of questions in one go. The options are what
    the user sees as tappable chips, so they are short and mutually exclusive
    unless the question asks for several answers.
    """

    model_config = ConfigDict(extra="forbid")

    questions: list[QuestionArgs] = Field(
        min_length=1, max_length=MAX_QUESTIONS_PER_BATCH
    )

    @field_validator("questions")
    @classmethod
    def clean_questions(cls, values: list[QuestionArgs]) -> list[QuestionArgs]:
        """Trim the question texts and drop the ones that cannot be rendered.

        A question with a single choice cannot become a row of chips, so it
        is dropped instead of taking the whole batch down with it: the other
        questions of the batch still reach the user.
        """
        trimmed = [
            item.model_copy(update={"question": item.question.strip()[:500]})
            for item in values
        ]
        return [item for item in trimmed if len(item.options) >= 2]

    @model_validator(mode="after")
    def validate_questions(self):
        """Refuse a batch that would render without a single choice."""
        if not self.questions:
            raise ValueError("A batch needs at least one question")
        return self


class SumAmountsArgs(BaseModel):
    """Arguments for `sum_amounts`."""

    model_config = ConfigDict(extra="forbid")

    amounts: list[Decimal] = Field(min_length=1, max_length=20)

    @field_validator("amounts")
    @classmethod
    def clean_amounts(cls, values: list[Decimal]) -> list[Decimal]:
        """Refuse a negative amount: the user picked a spending, not a refund."""
        if any(value < 0 for value in values):
            raise ValueError("An amount cannot be negative")
        return values


#: Words about the user's money or identity, compared without Vietnamese
#: marks; none belongs in a place name.
_PRIVATE_WORDS = re.compile(
    r"\b(?:"
    + "|".join(
        word.replace(" ", r"[\s-]*")
        for word in (
            "so du",
            "thu nhap",
            "tien luong",
            "muc luong",
            "luong thang",
            "tai khoan",
            "mat khau",
            "ngan hang",
            "so dien thoai",
            "sdt",
            "e mail",
            "gmail",
            "toi",
            "ho ten",
            "ten la",
            "name",
            "luong \\d+",
            "balance",
            "salary",
            "income",
            "password",
            "phone",
            "account",
            "bank",
        )
    )
    + r")\b"
)

#: A place name holds a few digits at most ("Quận 10", "2027"); more could
#: be a balance or a phone number however it is grouped.
_MAX_DESTINATION_DIGITS = 4
_MAX_DESTINATION_WORDS = 8


def _plain(text: str) -> str:
    """Lower case without any Vietnamese mark, đ read as d."""
    decomposed = unicodedata.normalize("NFD", text.lower().replace("đ", "d"))
    return "".join(c for c in decomposed if unicodedata.category(c) != "Mn")


def _is_place_char(char: str) -> bool:
    """A Latin letter (ø, ł too) with or without marks, a digit, or , - space."""
    if char in " ,-0123456789đĐ":
        return True
    base, *marks = unicodedata.normalize("NFD", char)
    return (
        base.isalpha()
        and unicodedata.name(base, "").startswith("LATIN ")
        and all(unicodedata.category(mark) == "Mn" for mark in marks)
    )


class EstimateGoalCostArgs(BaseModel):
    """Arguments for `estimate_goal_cost` (ADR 0018).

    Only what the search needs, in fields the server checks: the query is
    built from them by `goal_cost_query`, never from chat text, and carries
    no balance, income, name or e-mail. `destination` is the user's words as
    the model copies them, so it is held to a place name.
    """

    model_config = ConfigDict(extra="forbid")

    destination: str = Field(min_length=1, max_length=80)
    people: int = Field(ge=1, le=20)
    nights: int = Field(ge=0, le=60)
    #: YYYY-MM; a string, since the Gemini dialect has no date format.
    travel_month: str = Field(min_length=7, max_length=7)

    @field_validator("destination", mode="before")
    @classmethod
    def compose_destination(cls, value: object) -> object:
        """NFC first, so the length limit counts characters, not marks."""
        return unicodedata.normalize("NFC", value) if isinstance(value, str) else value

    @field_validator("destination")
    @classmethod
    def clean_destination(cls, value: str) -> str:
        """A place name: letters, digits, spaces, commas and hyphens only."""
        from app.application.chat import looks_like_injection

        if not all(_is_place_char(char) for char in value):
            raise ValueError("destination may hold only a place name")
        value = " ".join(value.split())
        if not any(char.isalpha() for char in value):
            raise ValueError("destination needs a place name")
        if sum(char.isdigit() for char in value) > _MAX_DESTINATION_DIGITS:
            raise ValueError("destination cannot hold a long number")
        if len(re.findall(r"[^\s,]+", value)) > _MAX_DESTINATION_WORDS:
            raise ValueError("destination is too long for a place name")
        if re.search(r"\b(?:https?|www)\b", value, re.IGNORECASE):
            raise ValueError("destination cannot hold a web address")
        if money_spans(value) or money_spans(_plain(value)):
            raise ValueError("destination cannot hold an amount of money")
        if _PRIVATE_WORDS.search(_plain(value)):
            raise ValueError("destination cannot hold personal finance data")
        if looks_like_injection(value):
            raise ValueError("destination cannot hold an instruction")
        return value

    @field_validator("travel_month")
    @classmethod
    def validate_travel_month(cls, value: str) -> str:
        """A calendar month written YYYY-MM."""
        if not re.fullmatch(r"[0-9]{4}-(?:0[1-9]|1[0-2])", value):
            raise ValueError("travel_month must be YYYY-MM")
        return value


def goal_cost_query(arguments: EstimateGoalCostArgs) -> str:
    """The search query, from a fixed template and the checked fields only."""
    year, month = arguments.travel_month.split("-")
    stay = f"{arguments.nights} đêm" if arguments.nights else "đi trong ngày"
    return (
        f"Chi phí tham khảo của chuyến du lịch {arguments.destination} cho "
        f"{arguments.people} người, {stay}, vào tháng {month}/{year}: vé đi lại, "
        "chỗ ở, ăn uống, vé tham quan. Ghi đơn vị tiền tệ của từng mức giá."
    )


class ToolSpec(BaseModel):
    """The declarative description of one tool."""

    model_config = ConfigDict(extra="forbid", arbitrary_types_allowed=True)

    name: str
    description: str
    writes: bool
    input_model: type[BaseModel]


@dataclass(frozen=True)
class ToolHandler:
    """A callable bound to one tool."""

    spec: ToolSpec
    handler: Callable[..., Awaitable[dict]]

    async def __call__(self, arguments: dict) -> dict:
        return await self.handler(arguments)


class ToolRegistry:
    """Validates and runs the tools the assistant may call.

    The registry is the only path from the model to a service. Arguments are
    validated with the tool's own model, so a malformed call never reaches
    the budget engine, and the handler only ever receives validated data.
    """

    def __init__(self, handlers: Sequence[ToolHandler]) -> None:
        self._handlers = {handler.spec.name: handler for handler in handlers}
        missing = set(TOOL_NAMES) - set(self._handlers)
        if missing:
            raise ValueError(f"Missing tool handlers: {sorted(missing)}")

    @property
    def names(self) -> tuple[str, ...]:
        """The names of every registered tool."""
        return tuple(sorted(self._handlers))

    def description(self, name: str) -> str:
        """The description of one tool."""
        return self._handlers[name].spec.description

    def writes(self, name: str) -> bool:
        """True when the tool writes finance data: plans, allocations, ledger.

        A proposal row is not finance data, so ``propose_rebalance`` is not a
        writing tool even though it inserts one.
        """
        return self._handlers[name].spec.writes

    def declarations(self) -> list[dict]:
        """The Gemini function declarations for the registered tools."""
        declarations: list[dict] = []
        for name in TOOL_NAMES:
            handler = self._handlers[name]
            schema = handler.spec.input_model.model_json_schema()
            declarations.append(
                {
                    "name": name,
                    "description": handler.spec.description,
                    "parameters": _clean_schema(schema),
                }
            )
        return declarations

    async def run(self, call: ToolCall) -> ToolOutcome:
        """Validate the arguments and run one tool.

        A validation failure, an ownership failure or a service error is
        returned as a structured outcome. Nothing is written when the
        arguments are invalid.
        """
        handler = self._handlers.get(call.name)
        if handler is None:
            return ToolOutcome(
                name=call.name,
                ok=False,
                error=f"Unknown tool: {call.name}",
                error_code="unknown_tool",
            )
        try:
            arguments = handler.spec.input_model.model_validate(call.arguments)
        except ValidationError as error:
            return ToolOutcome(
                name=call.name,
                ok=False,
                error=_validation_message(error),
                error_code="invalid_arguments",
            )
        try:
            data = await handler(arguments)
        except Exception as error:  # noqa: BLE001 - reported as a tool outcome
            return ToolOutcome(
                name=call.name,
                ok=False,
                arguments=tool_arguments(arguments),
                # A service error carries the sentence the user should read.
                error=getattr(error, "message", None) or str(error),
                error_code=getattr(error, "code", None) or "tool_failed",
            )
        return ToolOutcome(
            name=call.name,
            ok=True,
            data=data,
            arguments=tool_arguments(arguments),
        )


#: JSON-schema keywords the Gemini function-calling API does not accept.
_UNSUPPORTED_KEYWORDS = frozenset(
    {
        "additionalProperties",
        "title",
        "$defs",
        "$ref",
        "exclusiveMinimum",
        "exclusiveMaximum",
        "pattern",
        "examples",
    }
)

#: The Gemini type of every JSON-schema type.
_GEMINI_TYPES = {
    "string": "STRING",
    "number": "NUMBER",
    "integer": "INTEGER",
    "boolean": "BOOLEAN",
    "array": "ARRAY",
    "object": "OBJECT",
    "null": "NULL",
}


def _clean_schema(schema: dict) -> dict:
    """Convert a Pydantic JSON schema into a Gemini function declaration.

    The Gemini API accepts a narrower dialect than JSON Schema: it has no
    `exclusiveMinimum`, no `pattern` and no `anyOf`. A schema with those
    keywords is rejected before the request leaves the process, so the
    assistant would answer nothing at all.

    A nested model is another trap: Pydantic writes it into `$defs` and
    points at it with `$ref`, and the API knows neither. The reference is
    therefore resolved before the dialect conversion.
    """
    return _clean_node(_inline_refs(schema))


def _inline_refs(node: dict, defs: dict | None = None, depth: int = 0) -> dict:
    """Replace every `$ref` with the definition it points at.

    A schema that refers to itself is cut off after one round, so a recursive
    model cannot loop forever. The Gemini dialect has no way to express a
    recursion anyway.
    """
    if not isinstance(node, dict):
        return node
    definitions = defs if defs is not None else node.get("$defs") or {}
    if not definitions or depth > 8:
        return node

    reference = node.get("$ref")
    if isinstance(reference, str) and reference.startswith("#/$defs/"):
        name = reference.removeprefix("#/$defs/")
        target = definitions.get(name)
        if isinstance(target, dict):
            resolved = _inline_refs(target, definitions, depth + 1)
            return {key: value for key, value in resolved.items() if key != "$defs"}

    inlined: dict = {}
    for key, value in node.items():
        if key == "$defs":
            continue
        if isinstance(value, dict):
            inlined[key] = _inline_refs(value, definitions, depth + 1)
            continue
        if isinstance(value, list):
            inlined[key] = [
                _inline_refs(item, definitions, depth + 1)
                if isinstance(item, dict)
                else item
                for item in value
            ]
            continue
        inlined[key] = value
    return inlined


def _clean_node(node: dict) -> dict:
    """Clean one schema node and everything below it."""
    if not isinstance(node, dict):
        return node

    variants = node.get("anyOf")
    if isinstance(variants, list):
        node = _flatten_variants(node, variants)

    cleaned: dict = {}
    for key, value in node.items():
        if key in _UNSUPPORTED_KEYWORDS:
            continue
        if key == "type":
            cleaned[key] = _GEMINI_TYPES.get(value, value)
            continue
        if key == "properties" and isinstance(value, dict):
            cleaned[key] = {
                name: _clean_node(definition) for name, definition in value.items()
            }
            continue
        if key == "items" and isinstance(value, dict):
            cleaned[key] = _clean_node(value)
            continue
        cleaned[key] = value

    if "exclusiveMinimum" in node:
        cleaned.setdefault("minimum", node["exclusiveMinimum"])
    if "exclusiveMaximum" in node:
        cleaned.setdefault("maximum", node["exclusiveMaximum"])
    return cleaned


def _flatten_variants(node: dict, variants: list) -> dict:
    """Turn an `anyOf` into a single schema the Gemini API accepts.

    A nullable field becomes one schema with `nullable: true`. A field that
    accepts a number or a numeric string keeps the number, because the model
    sends a number and the argument model parses both.
    """
    flattened = {key: value for key, value in node.items() if key != "anyOf"}
    candidates = [item for item in variants if isinstance(item, dict)]
    nullable = any(item.get("type") == "null" for item in candidates)
    concrete = [item for item in candidates if item.get("type") != "null"]

    chosen: dict = {}
    for item in concrete:
        if item.get("type") == "number":
            chosen = item
            break
    if not chosen and concrete:
        chosen = concrete[0]

    for key, value in chosen.items():
        flattened.setdefault(key, value)
    for key in list(flattened):
        if key in _UNSUPPORTED_KEYWORDS:
            flattened.pop(key)

    if nullable:
        flattened["nullable"] = True
    return flattened


def _validation_message(error: ValidationError) -> str:
    """Describe the first invalid argument in a way the model can act on."""
    first = error.errors()[0]
    location = ".".join(str(part) for part in first.get("loc", ()))
    message = first.get("msg", "invalid value")
    return f"{location}: {message}" if location else message


def allocation_payload(allocations: Sequence[PlanAllocation]) -> list[dict]:
    """Convert allocations into the JSON shape the database expects."""
    return [
        {
            "group_key": item.group_key,
            "pillar": item.pillar,
            "daily_amount": str(item.daily_amount),
        }
        for item in allocations
    ]


def tool_arguments(arguments: Any) -> dict:
    """Render validated arguments as plain JSON data for the audit trail."""
    return arguments.model_dump(mode="json")
