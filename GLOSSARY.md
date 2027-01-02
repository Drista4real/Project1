# Shared domain glossary

- **Current assets**: the sum of wallet balances owned by the user and marked
  `is_included_in_total`. Opening wallet balances contribute to assets; monthly
  income is calculated from income transactions. Archiving a wallet does not
  change its inclusion flag.
- **Bank wallet**: a wallet of type `bank` with an active, verified SePay link.
  Its balance is the one SePay last reported; the user cannot edit it. A `bank`
  wallet without a link is an ordinary wallet (ADR 0021). _Avoid_: primary
  wallet.
- **Cash wallet**: the oldest wallet of type `cash` that is not archived. New
  entries start on it, and it is the one the user's stated cash amount sets
  (ADR 0021). _Avoid_: primary wallet, default wallet.
- **Wallet transfer**: money moved between two wallets of one user, such as an
  ATM withdrawal or a cash deposit. It is neither income nor spending, and it
  leaves current assets unchanged when both wallets are included in the total
  (ADR 0021).
- **Unexplained difference**: "Chênh lệch chưa rõ", the gap between the SePay
  balance of the bank wallet and the balance its entries give. It is shown
  after one hour and never counted as spending (ADR 0021). _Avoid_: missing
  expense.
- **Envelope capacity**: an explicitly configured pillar allocation or monthly
  budget against which the sum of category limits is checked. Category and parent
  limits describe nested allocations and are not added together as assets.
- **Initial wallet income**: newly received money explicitly recorded as a ledger
  income while creating a wallet. It increases assets once and contributes to
  income reports. An unused existing opening balance can be explicitly
  reclassified once as income, preserving the wallet balance.
- **Transaction tag**: a user-owned label linked to a transaction through
  `transaction_tags`. A `#hashtag` search matches attached tag names, ignoring
  Vietnamese tone marks and spaces; ordinary search also examines notes.

- **Guest**: a Supabase anonymous user with a private UID and server-stored finance
  data. It requires a network connection and a retained session until linked.
- **Email linking**: verifying an email on the current guest identity, retaining
  its UID and financial records. It does not merge two existing accounts.
- **Recovery OTP**: an email code verified for password recovery before setting
  a new password. It is distinct from the code used for passwordless sign-in.
- **Physical AI tier**: deployment location, distinct from a logical AI
  subsystem. Tier 1 is the user device; Tier 2 is the application CPU backend;
  Tier 3 is cloud GPU inference/Foundation APIs. “Local” classification is on
  Tier 2, not necessarily on the user device.
- **Automatic background fallback**: the pipeline invokes the configured backup
  when a model fails or its quality gate is not met. Every model's fallback runs
  without a Gemini button or per-request approval dialog. Manual recovery is
  offered only when automatic processing cannot resolve the draft; final review
  before saving is separate from triggering fallback.
- **Fallback orchestrator**: the shared Tier 2 backend component that chooses
  text, original audio or original image according to the failing operation,
  validates the result and enforces a common cloud-call/retry budget. Low Model 1
  classification confidence alone does not trigger audio or image re-extraction.
- **Combined multimodal fallback**: one Gemini audio/image request proposes both
  source-grounded extracted data and an allowed category. A complete validated
  result goes to review without another cloud classification call. Enable this
  route only after task-specific quality evaluation; otherwise keep the normal
  extraction-to-local-classification path within the same cloud-call budget.
- **Classification fallback**: automatically resolve a category from usable text when Model 1
  is unavailable or below its confidence threshold. Typed text, Model 3
  transcripts and readable Model 4 descriptions share this path.
- **Modality fallback**: recover the input itself from original audio (Model 3)
  or an original receipt image (Model 4). Classification fallback cannot recover
  transcription or document extraction errors. Cloud-processing permissions are
  established before using the feature, not requested for each fallback.
- **Receipt scan**: image-based receipt extraction through Model 4. The app's
  "Ảnh hóa đơn" button captures or selects a JPEG/PNG/WebP image for the authenticated
  `/api/v1/ingestion/receipt` route (ADR 0008, #102). One receipt produces one
  editable expense draft using the printed VND total and date; its items never
  become additional expenses. The user reviews and confirms before saving.
- **Transaction draft**: an unpersisted proposed transaction that the user can
  review and edit. AI job completion does not mean a ledger transaction exists;
  user confirmation and a successful save are required.
- **Generated finance data**: saved cashflow forecasts, cashflow alerts, AI consultations,
  chat sessions and chat messages produced by the system. The app exposes reading;
  generic manual CRUD is unavailable. Alert read/resolve are separate user actions.
- **App lock**: a device authentication gate protecting the visible finance app
  after startup or loss of focus. It is distinct from signing in to an account.
- **Daily reminder**: an opt-in notification on the current device reminding the
  signed-in account to record transactions at a selected local time.
- **Filtered report**: an XLSX or PDF containing every transaction matching the
  selected date range, search query and tags. A wallet transfer is not income or
  spending when calculating report totals.

- **Budget plan**: a deterministic projection of a spending plan over a number of
  days, built from total income, fixed expenses, a savings target and a duration.
  It holds a spendable budget, a daily allowance, a survival floor and a daily
  allocation per planning group. It projects `public.budgets`; it never replaces
  the configured envelope limits, which stay the source of truth.
- **Survival floor**: the minimum daily allowance a plan may fall to before a
  purchase is classified as critical. It is derived from the fixed expenses per
  day and can be overridden by the user.
- **Planning group**: one of `food`, `transport` or `lifestyle`. Every group maps
  to exactly one envelope pillar: `food` and `transport` to `needs`, `lifestyle`
  to `wants`, and `other` to `unexpected`.
- **Rebalance**: a confirmed change of the remaining daily allocation after a
  purchase. It reduces cuttable pillars in a fixed order (`wants`, `culture`,
  `unexpected`) and never drops a funded pillar below its existing category
  limits. The allocation, the purchase, the actual spend and the plan version
  are written in one database transaction. A rebalance is applied only from
  a rebalance proposal the user tapped, never from figures a client sends.
- **Purchase impact**: the deterministic verdict for a proposed purchase:
  `SAFE`, `WARNING_REBALANCE_NEEDED`, `CRITICAL_DANGER` or `INSUFFICIENT_DATA`.
  The engine never estimates when the balance history is too short.
- **Rebalance proposal**: a stored preview a tap can apply. Kind `PURCHASE`
  previews a rebalance for one purchase; kind `GOAL` previews a goal plan
  that replaces the current plan from tomorrow (ADR 0018). It binds the plan
  version, the finance revision and the Vietnam day it was read at, and
  expires after ten minutes or at the end of that day. Its options are
  untrusted: confirming it recomputes them (ADR 0013).
- **Finance revision**: a per-user counter that only grows. Every statement
  writing the user's transactions, budgets, categories, plans or daily
  allocations, or a system category, raises it at least once, possibly by
  more than one. A proposal read at another revision is stale.
- **Proposal option**: one choice of a proposal, named by a stable
  `option_id` (`APPLY`, `APPLY_BELOW_FLOOR`, `CANCEL`); with the proposal id
  it names exactly what the user tapped.
- **Tap evidence**: the user's own chat message, written after the proposal,
  that carries the token `(mã đề xuất <proposal_id>/<option_id>)` of the chip
  they tapped. The server, never the model, names it, and confirming a
  proposal without it writes nothing (ADR 0015).
- **Proposal claim**: the shared check every RPC that applies a proposal runs
  first: lock the plan, the finance revision and the proposal, replay a used
  key, then refuse with `PT409` a proposal that is not `ACTIVE`, is past its
  expiry or its day, or was read at another plan version or revision
  (ADR 0015).
- **Source wallet**: the owner's wallet, not archived, that pays for a
  purchase. A purchase proposal stores it, and a new proposal with another
  wallet voids the earlier ones of the plan. The server offers the wallets as
  chips; an archived wallet is refused (ADR 0014).
- **Plan screen**: the screen that shows a budget plan: the daily allowance, the
  survival floor, the split across the four pillars and the planning groups, and
  the day-by-day projection. It renders the engine's figures and computes none
  of them.
- **Remaining plan budget**: the spendable budget of a plan minus the confirmed
  spending recorded inside the plan window. It is read from real rows, not
  projected; a plan without a projection has no known remaining budget.
- **Current plan**: the one plan the simulation and the chat act on. Among the
  owner's `ACTIVE` or `REBALANCED` plans that have started and not expired, it
  is the one with the latest `start_date`, then the larger id. A plan expires
  after its last day, `start_date + duration_days - 1`, in Vietnam time, and
  becomes `EXPIRED`. A plan that has not started is never current.
- **Goal plan**: a budget plan made for one saving goal. It starts tomorrow,
  ends on the current plan's last day and spends what the current plan has
  left, less today's remaining allowance. It replaces the current plan from
  its first day; the old plan is not changed, it simply stops being current
  (ADR 0018). _Avoid_: goal version, goal rebalance.
- **Active goal**: the saving goal the current plan names. A user has at
  most one; other goals in progress are only tracked.
- **Goal savings target**: the savings target of a goal plan: the goal's
  missing amount spread evenly over the days to its deadline, taken for the
  plan's days and rounded up to the cent, or the whole missing amount when
  the deadline falls inside the plan. It is fixed when the user confirms the
  plan and never follows later edits of the goal.
- **Saved amount**: X of "đã để dành X": the savings target of the current
  plan, which the user says they set aside for the goal that plan names.
  Confirming the next goal plan adds it to the goal's current amount; nothing
  adds it on its own (ADR 0018). _Avoid_: deposit, contribution.
- **Goal cost estimate**: a Grounded Result about what a goal may cost, kept
  as it came with its Search Suggestions, its sources and the moment it was
  fetched. It is advice in the chat, never parsed into prices or stored as
  data; the user still types the goal's amount. Built but off until the
  gates of ADR 0018 pass. _Avoid_: price quote, price list, goal budget.
- **Grounded Result**: the text Gemini answers with Google Search grounding,
  with the sources its supports cite. It is shown unmodified or not at all
  (ADR 0018). _Avoid_: search summary.
- **Search Suggestions**: the `searchEntryPoint` HTML of a Grounded Result,
  which the client must render as given. _Avoid_: search chips.
- **Savings target**: the money one budget plan sets aside over its whole
  window. _Avoid_: monthly savings target, target amount.
- **Monthly savings target**: a default on the user's profile that plan
  setup offers. It is never a plan input by itself. _Avoid_: savings target.
- **Target amount**: the total a saving goal needs. What is still missing
  is the target amount less the goal's current amount. _Avoid_: savings
  target, goal budget.

- **Month-end forecast**: the balance expected at the end of the current
  Vietnam month and the money a day may cost, computed by a fixed formula from
  recorded data (ADR 0022). _Avoid_: cashflow forecast, which names the saved
  rows of the retired model.
- **Flexible spending**: expenses that are not fixed expenses. A transfer is
  not an expense. Entries under "Cần kiểm tra" are included (ADR 0022).
- **Unpaid fixed expense**: an active recurring expense due this month that no
  ledger expense settles. It is derived on each read and never stored
  (ADR 0022).

- **Conversational canvas**: the home screen of the app. It hosts the assistant
  conversation, the quick question suggestions and the composer. It is a view of
  the conversational assistant, not the ledger.
- **Ledger**: the transaction ledger screen. It keeps its own navigation entry
  next to the conversational canvas; renaming the home screen does not merge or
  remove it.
- **Chat session**: one conversation between the user and the assistant. It owns
  the collected slots, the messages and the tool trace.
- **Budget slots**: the plan inputs the assistant collects across turns
  (`total_income`, `duration_days`, `savings_target`, `fixed_expenses`). They are
  stored on the chat session, so the context survives a turn change or an app
  restart.
- **Goal slots**: the saving goal the assistant collects for a goal plan: the
  goal's id or name, one amount source and the deadline. The server writes
  them from the goal plan tool's checked arguments, under the `goal` key of
  the budget slots, and clears them when the plan is confirmed or put off
  (ADR 0018). _Avoid_: goal draft.
- **Goal chips**: the question options that name the user's goals in
  progress, built by the server from the database, at most four plus "Tạo
  mục tiêu mới". Only the user's tap on one names a stored goal; the
  assistant never does (ADR 0018). _Avoid_: goal list.
- **Deadline chips**: the options of a deadline question, 3, 6 or 12 months
  from today, whose dates the server computes (ADR 0018).
- **Tool trace**: the record of one tool invocation on a message
  (`tool_name`, `tool_args`, `tool_result`). It is written for auditing only; the
  ledger never stores the trace as finance data.
- **Question options**: the choices the assistant offers with a question, at
  most five. They reach the user as tappable chips labelled A, B, C, D, E plus a
  "Khác" chip that opens a text field. The user answers by tapping one, so the
  question never has to be typed by hand. They are stored in the tool trace of
  the question message and restored from there. A choice the model offers too
  many of is trimmed instead of refused, so one slip never costs the user the
  questions of the whole batch.
- **Question batch**: the set of questions one assistant turn carries. A turn
  offers every question it still needs at once, so the user answers them in
  one message instead of one turn per question.
- **Multi-select question**: a question whose user may pick several answers,
  such as the fixed expenses they have. Its options are independent of each
  other.
- **Exclusive option**: an answer that rules the other answers of its own
  question out, such as "no fixed expense". Picking it clears the other
  options of that question; it never clears the options of another question.
- **Deterministic guard**: the rule that the language model may only propose a
  tool call. The validation, the money arithmetic and the database write are
  owned by the backend service and the database function.
- **Tool declaration dialect**: the narrower JSON-schema subset the Gemini
  function-calling API accepts. It has no `exclusiveMinimum`,
  `exclusiveMaximum`, `pattern` or `anyOf`. The registry converts a Pydantic
  schema into this dialect before the request leaves the process; the
  argument validation stays strict.
- **Provider availability**: the state of the conversational provider, reported
  as a 503 with an actionable message. It is distinct from a schema problem:
  a missing migration never reports the assistant as unavailable.
- **Migration state**: whether the database has the columns and tables a
  feature needs. Until migration `202611010002` is applied the chat keeps
  working and only the collected slots and the tool trace are dropped.
- **Money amount on the wire**: an amount is a `Decimal` on the server and
  travels as a JSON string, so the precision of the cent survives the round
  trip. A client must accept a string and a number for the same field.
- **Supabase project alignment**: the backend and the app must use the same
  Supabase project. The backend validates a token against its own
  `SUPABASE_URL`; a token signed by another project is refused with a 401.
