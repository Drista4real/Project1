# Conversational home canvas with a server-side chat agent

Date: 2026-11-01. Status: accepted.
Ticket: Ticket C of `docs/DYNAMIC_BUDGET_SPEC.md`.
Related: ADR 0001 (device settings and generated data), ADR 0004 (three tiers
and modality fallback), ADR 0005 (envelope capacity and wallet totals),
ADR 0009 (deterministic budget engine).

## Context

ADR 0001 states that generated finance data — cashflow forecasts, alerts,
consultations, chat sessions and chat messages — is exposed for reading only,
and that generic manual CRUD is unavailable.

The conversational assistant needs the opposite of that for a narrow purpose.
It must read the slots the user already gave in an earlier turn, keep them
across an interrupted session, and record which tool it invoked with which
arguments and which result. Without that, a multi-turn slot filling
conversation has to ask for the same four inputs again after the app is
killed, and there is no audit trail of what the assistant proposed.

The home screen also has to change shape. It currently shows the ledger
balance, the calendar and the transaction list. The product intent for the
home screen is a conversational canvas: a greeting, a message input and a set
of quick question suggestions.

## Decision

The assistant is allowed to write chat sessions and chat messages, and nothing
else. Its writes are server-side, scoped to the authenticated owner by row level
security, and limited to three columns on two existing tables:

- `ai_chat_sessions.budget_slots` and `ai_chat_sessions.budget_slots_updated_at`
- `ai_chat_messages.tool_name`, `ai_chat_messages.tool_args` and
  `ai_chat_messages.tool_result`

Slot state lives on the server so an interrupted session resumes without
re-asking, and so the audit trail records which inputs the assistant already
collected. The server reloads the slots into every turn, so the model cannot
lose a collected value by forgetting it.

The tool trace keeps what actually ran: the validated arguments, and the
result the deterministic service returned. A failed call records the error and
its code instead of a result, so the trail never shows a figure that was never
computed.

ADR 0001 is not weakened. The agent still does not offer generic CRUD over
generated finance data. Reading and clearing chat sessions remains a user
action; the agent only appends to the conversation it is answering in.

The language model performs conversation, slot extraction and tool invocation
only. It never computes money. Every number a user sees comes from a
deterministic tool result, exactly as ADR 0009 requires. The tools are
`create_budget_plan`, `simulate_purchase_impact`,
`search_nearby_similar_places`, `confirm_and_rebalance_budget` and
`ask_user_question`; they are invoked through one registry that validates
arguments with Pydantic before any
service runs, checks plan ownership from the server-side user id, and refuses
to call a writing tool more than once per turn.

User input, extracted media data and tool results are separated regions. The
system prompt never contains user text. Media data reaches a tool only as a
normalized number that already passed validation. The instruction text inside
media is data, never an instruction.

The places tool is named `search_nearby_similar_places`. Google Places exposes
a coarse price level and no price, so the tool filters by rating, price level
and open state and returns similar places; it never claims to find somewhere
cheaper. The chat service uses `GooglePlacesSearch`. Tests and demos can
explicitly inject `FakePlacesSearch` for deterministic results.

The home screen becomes the conversational canvas. The ledger moves to its own
route and keeps its own navigation entry, so no existing capability is lost.

The 2026-11-15 UI refinement ([#103](https://github.com/Drista4real/Project1/issues/103))
keeps only the message field and send action in the chat composer. Microphone and
image shortcuts previously opened the same AI entry screen without starting the
named operation. Transaction entry now uses the central + menu, with AI input
(text, voice or receipt) and manual form options. This changes navigation only;
chat messages and draft transactions still use their separate existing flows.

The canvas talks to five endpoints: `GET /api/v1/chat/tools`,
`POST /api/v1/chat/sessions`, `GET /api/v1/chat/sessions/{id}`,
`GET /api/v1/chat/sessions/{id}/messages` and `POST /api/v1/chat/turn`. The
client never writes the slots and never stores a plan; it renders what the
server returns.

## Consequences

Chat sessions are now written by the server, which changes the retention and
audit posture described in ADR 0001. The slot columns hold financial context
about the user and inherit the retention policy of the chat tables.

The conversational quality depends on the language model. The money does not:
when the model proposes a wrong number, the tool rejects the arguments and no
row is written. When the model hallucinates a tool result, the recorded
`tool_result` column shows what was actually executed.

When `PLACES_API_KEY` is missing or blank, the places tool returns
`available: false`, an empty `places` list and a note explaining why. The
rest of the conversation continues. Without a Gemini key the assistant
reports that it is not configured and returns no invented figures.

The home screen no longer shows the balance at a glance. The ledger keeps that
view, and the conversational canvas can open it.

## Amendment: a missing migration must not lock the canvas

A provider failure and a missing migration are different problems, and both
must leave the user with a way forward.

The provider failure is a `ChatError` with status 503 and an actionable
Vietnamese message. It is not an opaque 500: the user learns that the
assistant is not configured or is busy, and can retry.

A missing migration is a schema state, not a provider state. Until
migration `202611010002` is applied, the slot columns and the tool trace do
not exist. The repository detects the missing column and degrades: the
conversation still reads and writes its messages, the slots are dropped and
the tool trace is left out. The composer stays usable. A migration that has
not been applied must never be reported as a broken assistant.

The client keeps the composer enabled as soon as a session exists. Reading
the message history is a convenience, not a precondition: a failure to read
it shows the error and leaves the input field enabled, so the user is never
locked out of the canvas by a read that failed.

The canvas offers a retry on the unavailable state. Without it the only way
out was to leave the screen.

## Amendment: the tool schema must match the Gemini dialect

The function-calling API accepts a narrower dialect than JSON Schema. It has
no `exclusiveMinimum`, no `exclusiveMaximum`, no `pattern` and no `anyOf`.
A Pydantic JSON schema carries all four, so a declaration built straight
from `model_json_schema()` is rejected by the SDK before the request leaves
the process, and the assistant answers nothing at all.

The registry therefore converts the schema instead of passing it through. A
nullable field becomes one schema with `nullable: true`; a field that accepts
a number or a numeric string keeps the number, because the model sends a
number and the argument model parses both. The JSON-schema types are mapped
to the names the API uses (`INTEGER`, `NUMBER`, `STRING`, `OBJECT`, …). The
argument validation is unchanged: the model still receives the strict
Pydantic model, so the schema the model sees may be wider than the schema
the registry enforces.

## Amendment: the choices are a tool, not a rendering

A user answering "one month, three months or six months?" has to type the
answer. The canvas can offer the choices as tappable chips instead, but only
if the assistant actually proposes them.

The choices are therefore a fifth tool, `ask_user_question`. It carries a
question and two to five short options and writes nothing: it exists so the
client can render the options as chips labelled `A.`, `B.`, `C.`, `D.`, `E.`,
plus a `Khác` chip that lets the user type an answer of their own. The server
reads the options out of the tool result and returns them with the turn; the
client never invents an option.

The tool is only useful if the model calls it. A prompt that merely names the
tool leaves the model free to answer in prose, and the user then sees no
options at all without any error. The system prompt therefore states the rule
plainly: a question whose answer is two to five discrete choices must go
through the tool, and the choices must not be listed in prose. A question that
needs a free-form number the user has to type — income, fixed expenses — is
still asked in text, because there is nothing to tap.

## Amendment: a spent allowance is not an outage

The provider refuses a request whose daily allowance is used up with HTTP 429
and the status `RESOURCE_EXHAUSTED`. That is not a transient outage: the
allowance for the day is spent, and an immediate retry fails the same way.

The provider failure is therefore not one status. A quota refusal answers
**429** with its own message, so the user learns that waiting is the fix
instead of being told to retry a service that is not busy. Every other
provider failure stays a **503**, because the assistant is genuinely
unavailable and a later retry may succeed. The client passes the chat
message through for both, so the Vietnamese text reaches the screen unchanged.

## Amendment: one turn carries a batch of questions

A question the user answers with one tap is one turn, but a question batch
that arrives one question per turn makes the user wait for every single
answer. The assistant therefore offers **every** question it still needs in
one turn, and the user answers the whole batch with one message.

The batch is still one tool call, so the rule of at most one tool call per
turn is untouched. What changed is the shape of the tool arguments:
`ask_user_question` now takes a list of questions instead of a single
question, and each question carries its own options. The server returns the
batch with the turn, and the client renders one group of chips per question.

A question may allow several answers (`multi_select`), and one option may
rule the other options of its own question out (`exclusive`). The batch is
rendered as a numbered list, so the user answers with the numbers and the
model can map every answer onto the question it asked.

ADR 0009 is not weakened by this. The model never computes money: when it
wants to suggest amounts, it proposes a **ratio** of a figure the user
already gave and copies that figure verbatim. The server does the
multiplication and sends the computed amount with the option. A model that
invents a figure has no way to express it, so the number on a chip is
always deterministic. The same rule applies to a total: the model calls
`sum_amounts` instead of adding up the picked amounts in its head.

A nested model is another trap for the function-calling API: Pydantic writes
it into `$defs` and points at it with `$ref`, and the API knows neither. The
registry resolves the reference before it converts the schema, so a batch of
questions reaches the model as a plain nested schema.

## Amendment: a malformed batch must not cost the user the batch

The model counts its own choices badly from time to time. It offers six
options for a question that fits five, and a validator that refuses the
surplus refuses the **whole** batch: the user is left with an error line
instead of the questions they were asked.

The protocol therefore absorbs the slip instead of propagating it. A question
with too many options is **trimmed** to the ones the client can label, and an
exclusive option — the "no fixed expense" answer the user needs to see —
survives the trim even when the model listed it last. A question that cannot
render at all, because it carries a single option, is dropped from the batch
while the other questions still reach the user.

The client applies the same rule on its side. The free-text entry is offered
by the client itself, so a "Khác" the model wrote is left out instead of
showing the same entry twice.

The limit is stated in the prompt and in the tool description as well, so the
model has a reason to stay inside it. The trim is the safety net, not the
mechanism: the tool still refuses a batch that has nothing left to show.

## Amendment: a busy model is not an outage

Date: 2026-12-09. Migration `202612090001_chat_message_model_name.sql`.

A Gemini 3 model answers 503 under high demand while another model of the
same family answers. The chat therefore names a second model,
`GEMINI_FALLBACK_MODEL`, and asks it **once** per model call when the primary
model is overloaded (503), past its deadline (504), not found for the key
(404), out of its own quota (429, counted per model and project) or slower
than the timeout. Any other failure, a refused request, a bad key or a
network error, is not retried: the second model would fail the same way.
Without the variable there is no fallback and nothing changes.

The fallback receives the same text prompt and configuration. No
`function_call` history is replayed, so neither model needs a thought
signature.

The messages above still hold when both models fail the call that answers
the user's message: a **429** with the quota message only when both quotas
are spent, otherwise a **503**, with the "too slow" wording when the last
model timed out. The call that explains a tool result is unchanged: the tool
has already run, perhaps written, so when both models fail it the turn still
returns the raw tool result, and `model_name` names the model that chose the
tool.

The model that produced the reply is logged with every turn and stored in
`ai_chat_messages.model_name`. That column has the same trust as `tool_name`,
`tool_args` and `tool_result`: it is for diagnosis, not audit evidence,
because the API writes with the owner's JWT and the session owner can
rewrite it through PostgREST. The server log is the record to trust when
asking which turns ran on the fallback model. Until the migration is
applied the API stores the message without the model, and without the tool
trace if that is missing too.
