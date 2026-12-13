# Goal plan in chat

Date: 2026-12-10. Status: accepted.
Builds on ADR 0005 (envelope capacity), ADR 0009 (deterministic budget
engine), ADR 0010 (conversational canvas), ADR 0012 (current budget plan),
ADR 0013 (proposals and finance revisions), ADR 0015 (confirm a proposal the
user tapped) and ADR 0017 (plan tables read-only to clients).

## Context

A user tells the assistant a goal, such as a trip to Đà Lạt. The assistant
asks for a deadline when there is none, settles the amount the goal needs,
proposes how to change the spending plan to reach it on time, and, once the
user taps to agree, starts the changed plan.

The large purchase flow never touches savings: a purchase is absorbed by
cutting the remaining allocation. The goal flow is the opposite on purpose:
it raises `savings_target`. Every constraint of the existing flows still
holds. The language model computes no money and every figure a user sees
comes from a deterministic tool or from the user (ADR 0009, ADR 0010); a
chat turn makes at most one tool call; `public.budgets` is the only source of
envelope limits (ADR 0005); finance data is written only after the user
confirms, through a stored proposal and a tap (ADR 0013, ADR 0015); and
`budget_plans` and `daily_allocations` are written only by checked database
functions (ADR 0017).

What exists today, read from the repository on 2026-12-10:

- `savings_target` is a column of `budget_plans`: the money a plan sets
  aside over its whole window, not per month. `create_budget_plan`
  (`202612060002_budget_plan_write_rpcs.sql`) computes
  `spendable = total_income − fixed_expenses − savings_target` and refuses
  a plan whose spendable budget is not above zero.
- `monthly_savings_target` is a column of the user's profile. It is only a
  default the setup screen offers (`SetupDefaults`), never a plan input.
- `saving_goals` exists in the base schema (`frontend/supabase/schema.sql`):
  `target_amount` (above zero), `current_amount` (default 0; `>= 0` from
  `202610030002_management_guards.sql`), a nullable `target_date`, and
  `status` in `in_progress`, `completed`, `cancelled`. Its owner reads and
  writes it freely through the generic management API (`GoalInput`); no
  migration under `backend/supabase/migrations` creates it, and the finance
  revision does not track it. The hosted columns were not read.
- A plan has no end date column. Its last day is always
  `start_date + duration_days − 1` (ADR 0012). Among the functions a client
  can reach, only `confirm_budget_plan_proposal` and
  `expire_overdue_budget_plans` change a stored plan's status (ADR 0017).

## Decision

**A plan names its goal.** `budget_plans` gains a nullable `goal_id` that
references `saving_goals(id)` `ON DELETE SET NULL`. `savings_target` stays a
figure stored on the plan: it is computed deterministically from the goal
when the plan is proposed, shown to the user, and written once when the user
confirms. A plan does not follow its goal afterwards: editing, completing,
cancelling or deleting the goal never changes a plan that already exists.

- Reason: a plan is the record of what the user agreed to. Deriving
  `savings_target` from the live goal would let a write that no proposal and
  no tap covers change a running plan, since clients write `saving_goals`
  freely and the finance revision does not see it.
- `goal_id` is written only by the confirming RPC, a `SECURITY DEFINER`
  function; it bypasses row level security, so it checks itself that the
  goal's `user_id` is `auth.uid()` (ADR 0017's rule for every writer).
- `ON DELETE SET NULL` keeps a goal deletable through the management API
  while a past plan references it. The cascade updates `budget_plans` with
  the owner's rights, as the fixed expense marker of
  `202611280002_fixed_expense_transaction_marker.sql` does on
  `transactions`, and it raises the finance revision like any other update
  of the table (ADR 0013), so a proposal read before it is `PT409`.

**A goal plan is a new plan from tomorrow.** Applying a goal never rewrites
the running plan in place. The confirmation inserts a new plan whose
`start_date` is tomorrow in Vietnam (`Asia/Ho_Chi_Minh`) and whose last day is
the last day of the current plan, so its duration is
`n = current plan's last day − tomorrow + 1`. The running plan "ends at the
end of today" in exactly one sense: from 00:00 tomorrow it is no longer the
current plan, because ADR 0012 chooses the open plan with the latest
`start_date` that has started. This is the replacement ADR 0012 anticipated
("a replacement starts later and wins"), and it answers the question ADR
0012 left open: a goal does not raise the version of the old plan, it
replaces it.

- The old plan keeps its status, `ACTIVE` or `REBALANCED`, until its own
  last day, when `expire_overdue_budget_plans` sets `EXPIRED` as for any
  plan. No end date column is added, nothing writes `CANCELLED`, and
  `duration_days` of the old plan is never shortened.
- Today keeps a current plan: the old one, until midnight. There is no day
  without a plan.
- The confirming RPC refuses with `PT409` when the owner already has an
  open plan (`ACTIVE` or `REBALANCED`) whose `start_date` is after today.
  Such a plan would beat the goal plan when its day came, or tie with it
  tomorrow.
- When the current plan's last day is today, `n` would be 0: no goal plan
  is proposed, and the assistant says so.
- Open proposals of the old plan: inserting the new plan and its rows raises
  the finance revision, so every `ACTIVE` purchase proposal read before the
  confirmation is `PT409` (ADR 0013). A purchase previewed later today acts
  on the old plan, which is still current, and its proposal dies at
  midnight with its Vietnam day.
- E, R and `B_spendable` of the purchase flow: until midnight they are the
  old plan's. From tomorrow they are the goal plan's: `B_spendable` is the
  new spendable budget, E counts expenses from 00:00 of tomorrow, and the
  large purchase label of policy `large-purchase-v1` uses the new
  `B_spendable` and daily allowance. The old plan's E still spans its whole
  window, but nothing reads it once the plan is no longer current.

**The goal plan spends what is left (carry over).** A goal plan exists only
on top of a current plan: its money is what the current plan has left. The
inputs are read on the proposal's Vietnam day:

- `R`: the current plan's remaining budget, `B_spendable − E`, read from the
  shared balance adapter exactly as the purchase flow reads it (ADR 0009
  amendment, ADR 0013). Unknown R is `INSUFFICIENT_DATA` and no proposal.
- `today_reserve = max(0, today's allocation − today's spending)`: the
  current plan's `daily_allocations.amount` summed over the groups on
  today's date, less the expenses dated today that E counts.
- `carry = R − today_reserve`.
- `fixed_new = max(0, fixed_expenses − marked)`: the current plan's
  `fixed_expenses` less the expenses marked against it through
  `transactions.fixed_expense_plan_id`, capped as E caps them.
- `total_income_new = carry + fixed_new`, `fixed_expenses_new = fixed_new`,
  `savings_target_new` from the next paragraph, so
  `spendable_new = carry − savings_target_new`.

Reason: the user has already been paid for the current window and has spent
part of it. A plan built from a freshly declared income would count the same
money twice in the middle of a month.

**The savings target of a goal plan.** Let
`G = target_amount − current_amount` of the goal, `s` tomorrow, `T` the
goal's `target_date`, both Vietnam dates, `D = T − s + 1` and `n` the goal
plan's duration.

- `T` must be tomorrow or later (`D ≥ 1`); a goal without a date is asked
  for one first. `G ≤ 0` means the goal is reached: no goal plan.
- If `D ≤ n`, `savings_target_new = G`: the deadline falls inside the plan.
  The plan is not cut at `T`; the money set aside is part of `carry`, which
  the user already holds, so it is set aside from the plan's first day.
- Otherwise `savings_target_new = ⌈G × n / D⌉`, rounded up to the cent
  (`0.01`): the goal's even pace over the plan's days. Rounding up means a
  chain of plans never ends short of `G` by a rounding.
- Example, checked with Python: `G = 10,000,000.00`, `s = 2026-12-11`,
  `T = 2027-03-31`, current plan ending `2026-12-31`: `D = 111`, `n = 21`,
  `G × n / D = 1,891,891.8918…`, so `savings_target_new = 1,891,891.90`.
  With `R = 6,000,000.00`, today's allocation 300,000.00 and today's
  spending 120,000.00, `carry = 5,820,000.00`; with `fixed_expenses` of
  3,000,000.00, of which 2,000,000.00 are marked, `fixed_new` is
  1,000,000.00, `total_income_new` is 6,820,000.00 and `spendable_new` is
  3,928,108.10.
- A goal longer than one plan is reached by a chain of goal plans. Each is
  proposed again, with `G` and `D` read afresh, so a short or long period
  corrects the next one. No job creates the next one: when a plan ends the
  user creates the next plan through the existing flow and then applies the
  goal on top of it, which starts on that plan's second day.

**One active goal (MVP).** The active goal is the `goal_id` of the current
plan, nothing else. `saving_goals` may hold several `in_progress` rows, as
the management screen already allows; no unique index is added. Applying a
goal plan for another goal replaces the active one from tomorrow, and the
confirmation chip names the goal it replaces. Instalment and borrowing goals
are out of scope.

**Goal life cycle.** The goal keeps its existing statuses. A goal plan can be
proposed for an existing `in_progress` goal of the caller, or for a new goal
that the confirmation creates, and only with `G > 0`.
`current_amount` changes only by the user: on the management screen, or by
the "đã để dành X" choice of the next goal plan's confirmation. There, `X` is
the `savings_target` of the current plan when that plan's `goal_id` is the
same goal; the server reads it, the confirmation chip states it, and the
confirming RPC adds it to `current_amount` in the same transaction that
inserts the new plan, before `G` is recomputed. Nothing adds money to a goal
on its own: a plan's savings are a reservation, and the user may not have
moved the money. A reached or cancelled goal leaves the running plan as it
is; the user moves to an ordinary plan by the existing flow.

**Feasibility.** The engine compares the goal plan with a baseline: today's
daily allocation of each planning group of the current plan, times `n`.
Every level below reuses the floors of the purchase rebalance
(`_pillar_floors` and `_group_floors`, the category limits of ADR 0005 read
as ADR 0015 reads them, for the month of the new plan's first day), so no
level breaks an envelope limit. The cut order is `lifestyle` (pillar
`wants`) first, then `food` and `transport` (pillar `needs`); a plan has no
group in `culture` or `unexpected`, so the rebalance's order reduces to
these two steps.

| Level | When | Options |
| --- | --- | --- |
| `FITS` | `spendable_new` covers the baseline; the surplus goes to `lifestyle`, the last group, as `create_budget_plan` puts a remainder | `APPLY`, `CANCEL` |
| `CUT_WANTS` | `lifestyle` absorbs the shortfall without going below its floor | `APPLY`, `CANCEL` |
| `CUT_NEEDS` | `lifestyle` is at its floor and `food` and `transport` absorb the rest, each above its floor | `APPLY`, `CANCEL` |
| `BELOW_FLOOR` | any of the three above whose daily allowance falls below the survival floor | `APPLY_BELOW_FLOOR`, `CANCEL` |
| `INFEASIBLE` | `spendable_new ≤ 0`, or the groups at their floors still exceed it | none: no proposal row |

The survival floor of the goal plan is derived as `create_budget_plan`
derives it, `fixed_new / n`; an override on the old plan is not carried over.
Below it only `APPLY_BELOW_FLOOR` is consent, as in ADR 0015, and the user
decides by tapping it. `INFEASIBLE` writes nothing, as in ADR 0013; the
assistant gives the reason and the user may enter another amount or a later
deadline, which is a new proposal. The engine never proposes a smaller goal
amount: that would be a target amount from a source the next paragraph does
not allow.

`create_budget_plan` takes integer group ratios, which cannot express a cut
that spares `needs`. The goal plan's allocation is therefore computed in
Python for the preview and again by a new SQL function at confirmation,
with the rounding of `create_budget_plan` (half away from zero, divisions
at scale 20, the last day taking the remainder of its group). The rules live
in two places, as ADR 0017 already accepts for plan creation; a cross-check
test must run both on the same set of cases, including amounts that are
hard to round, and fail on any difference.

**Where the goal amount comes from (MVP).** The MVP has no price search. A
goal's `target_amount` comes from one of two sources:

1. an amount the user typed; or
2. `ratio × base_amount`, where `base_amount` is a figure the user gave and
   the model copies verbatim, multiplied by the server, as in ADR 0010.

The model never types an amount of its own. The confirmation chip states the
amount, so a tap is the user's consent to it.

**Proposal and confirmation.** A goal plan is previewed and applied through
the proposal machinery of ADR 0013 and ADR 0015, not a machine of its own.

- `propose_goal_plan` (a new chat tool, a name to be created) computes the
  levels above and stores a `budget_plan_proposals` row of `kind = 'GOAL'`
  through `create_budget_plan_proposal`, with the same TTL (ten minutes or
  the end of its Vietnam day), `source_revision`, request fingerprint,
  cancel function and idempotency key. It writes no plan, allocation, goal
  or event. Its `amount` is `savings_target_new`, which the `amount > 0`
  check of the table holds because `G > 0`.
- `plan_id` is the current plan, so it stays `NOT NULL`, and
  `claim_budget_plan_proposal` is reused unchanged. A user without a current
  plan is told to create one through the existing flow first.
- The proposal also carries the goal as the user reviewed it: the `goal_id`
  of an existing goal or none for a new one, and in both cases the name,
  `target_amount`, `current_amount` (0 for a new goal), `target_date` and
  whether it records "đã để dành X" with that `X`.
  `budget_plan_proposals` has no column for these yet, and
  `create_budget_plan_proposal` takes none of them. A forward migration adds
  the columns and extends that function to take the goal fields and store
  them in the same insert, after checking that an existing goal is the
  caller's and `in_progress`. The request fingerprint covers them, so a
  retry with other goal fields under one key is `PT409`, as ADR 0013 rules
  for any other field. Clients still cannot write proposals directly. The
  confirming RPC reads the goal fields from the row, never from the client.
- The chips and the tap evidence are ADR 0015's: an apply chip answers
  `<label> (mã đề xuất <proposal_id>/<option_id>)`, and the server writes the
  question from the review: the goal and the goal it replaces, the amount,
  "đã để dành X" when chosen, `savings_target_new`, the daily allowance before
  and after, and the floor shortfall first when there is one.
- `confirm_goal_plan` (a new chat tool) takes only `proposal_id` and
  `option_id` and calls a new RPC, `confirm_goal_plan_proposal`, which runs
  the shared claim as ADR 0015 and ADR 0016 planned for the goal plan.
- The RPC takes the server-supplied `confirmation_message_id` as
  `confirm_budget_plan_proposal` does, and the chat service sets it to the
  user message stored for the turn, whatever the model sent. The claim does
  not check the tap, so the RPC repeats ADR 0015's check itself, before any
  write: the message is the caller's, from the user, written after the
  proposal, in the proposal's chat session when it has one, and contains
  the whole token of the tapped option; otherwise `22023`.
- Existing goal: the RPC reads the proposal's goal id without a lock, as the
  claim reads the plan id, and locks that `saving_goals` row first, then
  calls `claim_budget_plan_proposal(id, 'GOAL', key, fingerprint)`. The goal
  is locked before the claim so the claim's clock is still read after the
  last wait (ADR 0015). After the claim it refuses with `PT409` when the
  goal is no longer the caller's or no longer `in_progress`, or when its
  name, `target_amount`, `current_amount` or `target_date` differs from the
  proposal's copy, even if every computed figure would still match: the tap
  approved that goal, not only its amounts.
- New goal: there is no row to lock, so the RPC calls the claim directly.
  It checks the proposal's copy against the bounds of `GoalInput` and the
  `saving_goals` checks (a name of 1 to 500 characters, `target_amount > 0`)
  and a
  `target_date` of tomorrow or later, `22023` otherwise, and inserts the
  goal `in_progress` with `current_amount` 0 in the transaction below.
  "đã để dành X" is never offered for a new goal, since no plan names it.
- After the claim, in both cases, it refuses with `PT409` when the plan is
  not the current plan, when another open plan starts after today, or when
  anything recomputed differs from the tapped option: `R`, `carry`,
  `fixed_new`, `G` after `X`, `savings_target_new`, the level, the floor
  flag and every group total. A recomputed result is never applied in place
  of the one the user saw.
- Then, in one transaction: insert the new goal, or add `X` to the existing
  one, insert the plan with `goal_id`, `start_date` tomorrow,
  `duration_days = n`,
  status `ACTIVE`, version 1, and its daily rows; write one audit event with
  the key and fingerprint; set the proposal `APPLIED`. The event needs a new
  `event_type` value, for example `GOAL_APPLIED`, since the check of
  `budget_plan_events.event_type` allows only `CREATED`, `REBALANCED`,
  `PURCHASE_CONFIRMED` and `CANCELLED`.
- Applying twice writes once: the key is derived from the proposal id and
  replays the stored receipt, and an `APPLIED` proposal is `PT409` whatever
  the key (B1 of ADR 0015). A proposal goes stale like a purchase proposal,
  by revision, version, day or expiry, and also by any change to the
  reviewed fields of an existing goal.
- Cancelling uses `cancel_budget_plan_proposal` and writes nothing.

**Price search: Gemini grounding, after the MVP.** The future price source
is Grounding with Google Search of the Gemini API, option A: a read-only tool
`estimate_goal_cost` sends its own Gemini request with only the
`google_search` tool enabled, no function declarations, through
`generate_with_fallback`. Option B, enabling `google_search` inside the chat
request itself, comes later still: combining built-in tools with function
calling was reported as Preview when this flow was planned, which this ADR
did not re-check, and it would put prices outside the tool trace. Grounding
is enabled only when both gates below are passed:

1. **Plan gate.** Grounding must be available to the project's API plan.
   The project uses the free tier. Google's pages disagree, read on
   2026-12-10: the per-model rows of the pricing page say "Not available"
   in the Free Tier column for `gemini-3.8-flash` and `gemini-3.6-flash`
   (the latter "Can be tested in Google AI Studio"), the "Pricing for
   tools" table says "500 RPD free (limit shared for Flash and
   Flash-Lite)", and the Additional Terms of Service describe Grounding with
   Google Search as usable "through Google AI Studio (as an Unpaid Service),
   and via Gemini API as a (Paid Service)". Until a test on the project's
   key or a statement from Google settles it, grounding counts as **not
   available** on the free tier.
2. **Terms gate.** The section "Grounding with Google Search" of the Gemini
   API Additional Terms of Service forbids caching, analysing or learning
   from Grounded Results, modifying them or interspersing other content
   with them or with Search Suggestions, and copying or storing them except,
   among other cases, their text in an end user's chat history for up to
   two years so the user can view it. When grounding is enabled, the app
   therefore shows the Grounded Result as it came, with its
   `searchEntryPoint` (Search Suggestions); the tool does not turn prices
   into structured data and the app keeps no price table; the user types or
   confirms the amount, which stays a typed amount. Whether even this
   reading complies is an **unverified risk**, not a legal conclusion; it is
   checked before enabling.

The controlled exception to ADR 0009 holds only after both gates: each price
is tied to at least one source in `groundingSupports`/`groundingChunks` and
a price without one is dropped, the user confirms or corrects the amount,
and every sum and the plan are computed by deterministic code. The query sent
out holds only a description of the goal, built by the server from the
collected goal slots, never from raw chat text: no balance, income or
identity. A grounding 429 does not fall back to the second model, because
the daily grounding cap is per project, shared by every model; whether the
error tells that cap apart from a model's own quota is unverified, so the
tool treats every grounding 429 as final. When the tool is not configured,
not available or fails, the assistant asks the user to type the amount, as
the places tool does without a key.

For when the plan changes, read on 2026-12-10 from the pricing and grounding
pages (high confidence on what they state): on a paid tier, grounding on
Gemini 3 and newer models includes 5,000 free search queries a month shared
by those models, then costs $14 per 1,000 queries; every unique non-empty
query the model runs is billed, which can be more than
`webSearchQueries` lists; and a default cap of 1,500 grounding requests a
day per project applies, reset at midnight Pacific time. Tokens are billed
on top at the model's rate.

**Estimates are not stored as data.** A goal cost estimate, when it exists,
lives only in the chat message and its tool trace, stamped with the moment
it was fetched; there is no table of estimates or prices, which the terms
forbid. Only the amount the user confirms becomes the goal's
`target_amount`. An amount the user corrects is a typed amount. An estimate
has no validity period of its own; the fetch date is shown with it.

## Consequences

- From the day after a confirmation the purchase simulation, the rebalance
  and the plan screen read the goal plan; their code does not change, only
  which plan is current (ADR 0012). Showing the active goal does need a
  change: the `BudgetPlan` model, its repository mapping and the plan API
  carry no `goal_id` yet.
- The list of open plans shows the old plan until its own last day, and its
  screen counts spending dated after the change, which the goal plan also
  counts. The API's paths compute only with the current plan (ADR 0012); the
  database functions do not, as the known limits below say.
- The chat gains two tools, `propose_goal_plan` and `confirm_goal_plan`.
  The rule of at most one tool call per turn is untouched: the flow takes at
  least a question turn, a proposal turn and a confirmation turn.
- New database objects are needed: `budget_plans.goal_id`, the goal columns
  of `budget_plan_proposals` with the matching parameters of
  `create_budget_plan_proposal`, a new `event_type` value, the allocation
  function and `confirm_goal_plan_proposal`. `claim_budget_plan_proposal`
  and `create_budget_plan` are not changed.

## Known limits

- `carry` is a snapshot taken at confirmation. Spending today beyond
  `today_reserve` after the user confirms is not reflected in the goal plan,
  whose money was already fixed; that money is counted twice.
- The first day of a new period is never goal-adjusted: the goal plan
  starts the day after the ordinary plan it replaces.
- The old plan's survival floor override is not carried over.
- A plan the user creates afterwards through `create_budget_plan`, which
  accepts any start date (ADR 0017), with a start of tomorrow or later
  replaces the goal plan by ADR 0012's rule, as any newer plan replaces an
  older one. Nothing guards the goal plan against it in the MVP.
- The old plan stays open after the goal plan becomes current, and
  `create_budget_plan_proposal` and `confirm_budget_plan_proposal` require
  an open plan, not the current one (`202611300001`); `authenticated` may
  execute both. A user who calls them directly, with their own tap token,
  can therefore still apply a purchase to the replaced plan. Only the API
  refuses a plan that is not current (ADR 0012). The gap predates this ADR,
  for any overlapping plans, but a goal plan makes an open, non-current plan
  routine. Closing it changes the rule of ADR 0015's RPC and is not decided
  here.
- Between the proposal's check and the commit, a plan created concurrently
  with a later start can still slip in; its insert raises the revision, so
  it is caught only if it commits first.
- The allocation rules live in Python and SQL, guarded by the cross-check
  test only.
- A typed amount is the user's word as the model reads it, as budget slots
  are (ADR 0010); no check compares the tool argument with the user's text.
  The confirmation chip shows the amount before the tap.
- **Free tier privacy.** Under "Unpaid Services", the Additional Terms of
  Service (effective 2026-03-23, read 2026-12-10, high confidence on what
  they say) let Google use submitted content and responses to improve its
  products, let human reviewers read them, and ask developers not to submit
  sensitive, confidential or personal information. In the EEA, Switzerland
  and the UK the paid-service terms apply instead. The pricing page answers
  "Used to improve our products" with "Yes" for the free tier and "No" for
  the paid tier. The goal flow runs inside the chat, so a goal, its amount
  and its deadline reach Gemini through the chat model under those terms.
  Whether that is acceptable is not decided here.
- **Free tier quota.** Rate limits apply per project and vary by model; the
  rate limits page does not publish the free tier RPM or RPD of
  `gemini-3.8-flash` or `gemini-3.6-flash` and points to Google AI Studio,
  so they are unverified. A 429 is likely to be more frequent than on a
  paid tier. The chat's fallback to the second model on a 429 stays as ADR
  0010 describes it, since each model has its own quota.

## Considered and rejected

- **`savings_target` derived from the active goals.** A client edit of
  `saving_goals`, which no revision tracks, would change a running plan
  without a proposal or a tap.
- **A new version of the current plan.** It would rewrite the allocation of
  days already lived or split one plan into two regimes under one
  `B_spendable`. A new plan keeps every stored plan a single regime.
- **Ending the old plan for real** (an end date column, `CANCELLED` at
  midnight, a shorter `duration_days`). The first changes the rule of ADR
  0012; `CANCELLED` today would leave today without a plan and needs a job
  at midnight; a shorter duration would contradict its stored rows and
  spendable budget.
- **A goal plan without a current plan** (`plan_id` nullable for `GOAL`).
  It needs a change to the claim and a source of money other than `R`; the
  existing plan flow covers a user without a plan.
- **A freshly declared income for the goal plan.** Mid-period it counts
  money already spent.
- **A unique index on `in_progress` goals.** Existing rows and the
  management screen already allow several.
- **`ON DELETE RESTRICT` on `goal_id`.** A goal referenced by any past plan
  could never be deleted.
- **Adding `saving_goals` to the finance revision.** Every goal edit would
  stale purchase proposals that never read a goal. Locking the goal row and
  comparing its reviewed fields at confirmation catches the edits that
  matter.
- **Adding saved money to the goal automatically at a plan's end.** It
  writes finance data no one confirmed, about money that may not have
  moved.
- **A smaller goal amount as an engine option** ("reduce the target"). It
  would be a target amount from a third source.
- **Rounding `savings_target` half away from zero.** A chain of plans could
  end a cent short of the goal.
- **Grounding in the MVP**, a **price table** and **prices parsed into
  structured data**: blocked by the two gates above.
- **A later deadline as an engine option**, and an expected date, the
  unallocated money or a daily savings figure in the engine's result. A
  later deadline is a new proposal the user asks for; the expected date is
  always `T`, and nothing is left unallocated, since the groups sum to
  `spendable_new`.

## Addendum (2026-12-10): the engine

The engine is `review_goal_plan` in `backend/app/domain/goal_plan.py`.
`public.goal_plan_allocation` (`202612100001_goal_plan_allocation.sql`)
computes the same result as `jsonb`, with the same keys and the same text for
every amount, for the confirming RPC to recompute. Both are checked against
`backend/tests/fixtures/goal_plan_cases.json`, whose expected outputs were
computed independently with exact fractions. Rules this ADR left open:

- **Not applicable is not infeasible.** When the current plan ends today
  (`n ≤ 0`), the target date is today or earlier (`D < 1`) or `G ≤ 0`, the
  result carries a `not_applicable_reason` (`NO_DAYS_LEFT`,
  `DEADLINE_NOT_AFTER_TODAY`, `GOAL_REACHED`) and no money figures. It is a
  field, not an exception, so the database function returns the same `jsonb`.
  `INFEASIBLE` has its own reasons: `NO_SPENDABLE_MONEY`,
  `BELOW_CATEGORY_LIMITS` and `TOO_SMALL_TO_SPLIT`.
- **Floors over `n` days.** The envelope floors are
  `_pillar_floors(capacity, n)`, as a purchase rebalance of the goal plan
  will read them. Known limit: a plan shorter than a month gets a strict
  floor, since the daily floor times `n` is close to the whole monthly
  limit. The purchase flow already has this for any short plan.
- **A group below its floor is raised to it first.** Today's allocation of
  the old plan was never checked against floors over `n` days, so a group
  can start under its new floor. It is raised to the floor before the level
  is decided, so no level leaves a group under its envelope. A pillar with a
  limit but no allocation today has no share to spread its floor by, so its
  first group (food for needs) holds the whole floor: a funded pillar at 0 is
  what a purchase rebalance refuses.
- **The needs split.** `CUT_NEEDS` puts lifestyle at its floor and splits
  the rest between food and transport in their baseline ratio, half away
  from zero to the cent, with food clamped to
  `[food floor, needs − transport floor]` and transport taking the rest.
  With no needs baseline, food takes its floor.
- **A negative last day is infeasible.** The last day takes the remainder
  of its group, as in `create_budget_plan`. A group total too small to split,
  such as 0.15 over 21 days (0.01 a day, −0.05 on the last day), would break
  `daily_allocations.amount >= 0`, so it is `INFEASIBLE` with
  `TOO_SMALL_TO_SPLIT`; the rounding is not changed. `create_budget_plan` has
  the same latent fault for a tiny group total; it is not changed here. For
  the same reason the last day can fall under the floor the earlier days keep,
  such as 21.11 over 21 days at a floor of 1.00 (1.01 a day, 0.91 on the last
  day): a pillar whose last day is under its daily floor is `INFEASIBLE` with
  `BELOW_CATEGORY_LIMITS`, since no day of the plan may break the category
  limits.
- **The floor flag.** `below_floor` is `spendable_new < survival_floor × n`,
  where `survival_floor` is the daily floor `create_budget_plan` stores,
  `fixed_new / n` to the cent (`daily_survival_floor`). It is the purchase
  verdict's `A < survival_floor × n` on the plan's first day with nothing
  spent, so a plan applied without `APPLY_BELOW_FLOOR` is never below its
  floor from its first day. Comparing with `fixed_new` unrounded would not
  be: with 21 days, `fixed_new` 21.11 and `spendable_new` 21.15, the stored
  floor is 1.01 and 1.01 × 21 = 21.21. Equal is not below. The result keeps
  the cut level and the flag, and its `level` is `BELOW_FLOOR` when the flag
  is set.
- **Pillars without a plan group.** Only needs and wants hold a plan group,
  so the engine ignores culture and unexpected limits. The purchase
  rebalance does not: `propose_rebalance` and the rebalance in
  `202611300002_confirm_budget_plan_proposal.sql` refuse a plan when a
  funded culture or unexpected pillar, which has no group, holds less than
  its floor, which is always. Any plan, the goal plan included, inherits
  this existing fault: a user with a culture or unexpected category limit
  cannot rebalance a purchase. It is fixed apart from the goal plan, by
  skipping a pillar that holds no group.
- **Inputs.** `today_spent` is the expenses dated today less those marked
  against the current plan. The engine reads nothing: the service of the
  proposal reads R, today's allocation and spending, the marked fixed
  expenses and the category limits of the month of tomorrow.
- **Inputs consistent with the source plan.** The engine assumes its inputs
  come from the running plan and does not check the columns a plan is
  stored in. Then `carry ≤ R ≤ spendable_old` and `fixed_new ≤ fixed_old`,
  so `total_income = carry + fixed_new ≤ total_income_old`, which already
  fits `NUMERIC(15, 2)`. This rests on `E ≥ 0`: E is total − min(M, fixed),
  and M sums the same rows as the total
  (`backend/app/infrastructure/repositories/plan_balance.py:142-152`,
  `exempt_fixed_expenses` in `backend/app/domain/budget_plan.py:442-451`),
  each above zero (`frontend/supabase/schema.sql:90`,
  `CHECK (amount > 0)`). The reader of the inputs (DAN-24) checks them
  against the source plan; inputs made up otherwise, such as R above the
  plan's spendable budget, can give a plan its table cannot store.
- **Precision.** Amounts reach 13 digits, so the engine computes with 60
  significant digits and the function divides at scale 20 on
  `numeric(60, 20)`; neither rounds before the cent.

## Addendum (2026-12-10): the database

`202612110001_goal_plan_proposals.sql` adds the goal columns and the new
`create_budget_plan_proposal`; `202612110002_confirm_goal_plan_proposal.sql`
adds `current_budget_plan_id` and `confirm_goal_plan_proposal`. Rules this ADR
left open or that change it:

- **The reviewed goal.** A proposal stores `goal_id` (`ON DELETE SET NULL`,
  as on `budget_plans`), `goal_is_new`, the name, `target_amount`,
  `current_amount`, `target_date`, `goal_sets_target_date` and
  `goal_saved_amount` (X). A CHECK ties the fields to the kind: none on a
  purchase, all but `goal_id` and X on a goal proposal. The earlier function
  stored goal proposals without a goal; the migration closes the open ones,
  and the CHECK accepts such a row only closed and with no goal field, so
  deleting its wallet, category or chat session still clears them on it.
  No CHECK requires
  `goal_id` for an existing goal: deleting the goal clears it, and such a
  CHECK would make the delete fail. The functions check it instead: the
  proposal function refuses an existing goal that is not the caller's or not
  `in_progress` with `22023`, and the confirmation refuses a goal id gone
  NULL with `PT409`.
- **A deadline the goal lacked.** This amends "insert the new goal, or add
  `X` to the existing one" above for a goal without a `target_date`. The
  proposal records that the goal had none (`goal_sets_target_date`) and the
  date the user gave. The confirmation writes that date only while the goal
  still has none; a date set meanwhile, even the same one, is `PT409`. A
  goal's existing date is never replaced: a proposal with another date is
  `PT409` when it is stored.
- **X.** The proposal function accepts X only when the proposal's plan names
  the goal and X is that plan's `savings_target`, `22023` otherwise; the
  confirmation checks it again, `PT409`. X is never offered for a new goal.
- **What the option holds.** The apply option stores the whole review of the
  engine and R. The confirmation compares the review it recomputes as `jsonb`
  and R as a number, and requires the proposal's amount to be the review's
  `savings_target` and its floor flag the review's `below_floor`. A review
  that is not applicable or `INFEASIBLE` applies nothing, `22023`.
- **The inputs at confirmation.** R is read as `confirm_budget_plan_proposal`
  reads it, up to the claim's moment. M, the marked fixed expenses, counts
  only inside the plan's window, as E does. Today's spending is the expenses
  dated today in that window less those marked against the plan. The
  category limits are the category budgets of the month of tomorrow; a pillar
  budget without a category is ignored, as ADR 0015 reads limits.
- **The current plan in SQL.** `current_budget_plan_id(user, day)` is ADR
  0012's rule: an open plan that has started and not passed its last day, the
  latest `start_date`, then the larger id. It is `SECURITY INVOKER` and
  internal, executable by neither `anon` nor `authenticated`, for any
  `SECURITY DEFINER` function that has already checked its caller.
- **Locks.** The confirmation locks an existing goal, then runs the claim,
  whose order is unchanged. A goal edit or delete locks the goal first and
  then, through the cascade, the plans and proposals that name it, so the
  two queue instead of deadlocking.
- **The new plan.** Its title is `Mục tiêu: <name>` cut to 120 characters,
  its `config_version` is `goal-plan-v1` (nothing constrains or branches on
  the column), and its `idempotency_key` is the confirmation's key. A key a
  plan already holds, such as one `create_budget_plan` used, is `PT409`, not
  a unique violation. The `GOAL_APPLIED` event belongs to the new plan; the
  old plan's id, version and R are in its `before_state`, and its `proposal`
  and `accepted` hold the review's groups, since both columns must be an
  allocation list (`202611010003`).
- **The event type check.** The CHECK on `budget_plan_events.event_type` was
  declared inline, so its name is PostgreSQL's
  `budget_plan_events_event_type_check`. The migration drops that name and
  any other CHECK on `event_type` alone before adding the new one.

Known limits:

- The API stores proposals without `chat_session_id`, as the purchase flow
  does, so a tap is any message of the owner, in any session, that carries
  the chip's whole token.
- The check for an open plan starting after today holds at the
  confirmation only. `create_budget_plan` checks no overlap (ADR 0012), so a
  plan it makes afterwards, or while the confirmation runs, can start later
  and become the current plan on its first day. Both orders end the same
  way; preventing it means an overlap rule for `create_budget_plan`.

## Addendum (2026-12-11): the proposal and the tools

`GoalPlanService` (`backend/app/application/goal_plan.py`) reads the engine's
inputs and stores the proposal; `propose_goal_plan` and `confirm_goal_plan`
(`backend/app/api/v1/chat_tools.py`) are the chat tools. Rules this ADR left
open or that change it:

- **One read of the window.** The balance adapter reads the expenses of E's
  window once and gives R, M and today's spending (`spending_snapshot` in
  `plan_balance.py`), as `confirm_goal_plan_proposal` counts them: M only
  inside the window, today's spending from 00:00 today in Vietnam, less the
  expenses marked against the plan. `remaining_balance` reads through the
  same function. The limits are the category limits of tomorrow's month, 0
  for a pillar without one.
- **The preview refuses what the confirmation refuses.** Without a current
  plan the tool answers 409 and asks the user to create one; an open plan
  that starts after today is 409 before R is read. The confirmation still
  checks both.
- **A stored goal is read, not sent.** The model names it by `goal_id`. The
  server reads its name, amounts and date, for the owner only; whether it is
  `in_progress` is left to the database (`22023`). An amount or a date the
  model sends must equal the stored one, 422 otherwise, so no figure the user
  did not review reaches a proposal. A goal without a date takes the date
  the user gave; without one the tool asks for it (422).
- **A new goal's amount.** Exactly one source: `target_amount`, typed by the
  user, or `ratio` (above 0, at most 1) with `base_amount`, multiplied by the
  server to the cent, half to even, the rounding of every ratio option (ADR
  0010). A stored goal takes at most one, which must equal its amount.
  `target_date` is a `YYYY-MM-DD` string checked by the argument model: the
  schema sent to Gemini keeps no `format`.
- **X.** `saved_previous_target` is a flag; the server reads X, the current
  plan's `savings_target`, when that plan names the goal. The flag for
  another goal or a new goal is 422; a plan that set nothing aside records
  no X.
- **Inputs consistent with the source plan.** Before the engine, R is at
  most the plan's spendable budget, M and today's spending are not negative;
  after it, `fixed_new` is at most the plan's fixed expenses and
  `total_income` at most its income. Anything else is `INSUFFICIENT_DATA`
  and stores nothing.
- **Nothing to apply, nothing stored.** A review that is not applicable or
  `INFEASIBLE` is an answer, not an error: the tool returns its level,
  `reason_code` and the sentence of `REASON_MESSAGES`, with no chip and no
  proposal row.
- **The stored proposal.** `algorithm_version` is `goal-plan-v1` and
  `amount` the review's `savings_target`. The apply option, `APPLY` or
  `APPLY_BELOW_FLOOR` with the floor flag, holds `review`, the engine's
  result as `model_dump(mode="json")`, and `remaining_balance`; `CANCEL`
  holds neither. The request fingerprint covers the kind, the plan, every
  reviewed goal field (id, name, target, current amount, date and X) and the
  day; the digest is built as for a purchase.
- **The result and the caption.** The tool returns the review as it is
  stored, R, today's daily allowance, the goal as the server read or
  multiplied it, the name of the goal it replaces and, below the floor, the
  shortfall `survival_floor × n − spendable_budget`, computed by the service.
  The server writes the question above the chips: the shortfall first, then
  the goal with its amount, its date and the goal it replaces, X, and the
  first day, n, the savings target and the daily allowance before and after.
  Goal names are cut to 60 and 30 characters, so every term fits the 500
  characters of a question.
- **The confirmation.** `confirm_goal_plan` takes the arguments of
  `confirm_and_rebalance_budget`. The chat service binds both confirmation
  tools: the tap is the turn's user message and the key is derived from the
  proposal, so a repeated tap replays the receipt (B2 of ADR 0015). The
  receipt of `confirm_goal_plan_proposal` is the tool's result as the
  database wrote it; the model explains it under the existing rule to quote
  only numbers in the result.
- **A conflict keeps its sentence.** A `PT409` of
  `create_budget_plan_proposal` reaches the user with the database's
  sentence, as the confirmations already did. This also changes the purchase
  proposal's message, which was the generic "Kế hoạch đã thay đổi, hãy tải
  lại.". `22023` stays 422 with its sentence.
- **The plan API** shows each plan's `goal_id`.

Known limits:

- The two tool schemas pass the SDK's declaration check but were not sent to
  the Gemini API.
- The system prompt says nothing of the goal flow yet (DAN-21): the model
  knows the tools only from their descriptions.
- The model's own words around a tool result, its explanation of a
  proposal or of a receipt, may contain figures nothing checks: the rule to
  quote only numbers in the result is an instruction, as in the purchase
  flow. The terms a tap applies are those of the server's caption, which
  the tests hold to the stored option.

## Addendum (2026-12-11): how the chat asks for a goal

The chat service (`backend/app/application/chat.py`), the tools
(`backend/app/api/v1/chat_tools.py`) and the system prompt
`finance-assistant-v5` (`backend/app/infrastructure/ai/chat/gemini_chat.py`)
carry the dialog of the Context. Rules this ADR left open or that change it:

- **The goal slots.** The session keeps the goal under a `goal` key of
  `ai_chat_sessions.budget_slots`, beside the plan slots; the column's check
  only asks for an object, so no migration is needed. The server writes it
  from the validated arguments of `propose_goal_plan`: `goal_id`, `name`,
  one amount source (`target_amount`, or `ratio` with `base_amount`) and
  `target_date`. The model never reports it, and the saved flag is not
  kept. A confirmed goal plan or a tap on "Hoãn lại, chưa áp dụng" clears
  the key; `DEADLINE_NOT_AFTER_TODAY` clears only `target_date`, as an
  ambiguous deadline does (see the three sources below); a 409
  without a current plan keeps it, so the goal survives planning first. A
  call's fields are merged into the stored goal, so a call that only adds
  the deadline keeps the name and the amount; a call for another goal id or
  name starts the key over, and one amount source replaces the other. A
  stored key that no longer reads is dropped alone: a broken goal never
  costs the plan slots.
- **The deadline chips.** A missing deadline is asked with
  `ask_user_question` options carrying `months_ahead` (1 to 60; the prompt
  asks for 3, 6 and 12), never with `ratio`. The server computes each date
  from today in Vietnam, in calendar months, clamped to the month's last
  day, and writes both the label, "3 tháng (dd/mm/yyyy)", and the answer,
  "Hạn dd/mm/yyyy (yyyy-mm-dd)". The amount is asked in words, in a turn of
  its own.
- **The deadline has three sources only.** The `target_date` the model sends
  is always dropped. One function of the chat service, `_server_deadline`,
  decides the date that reaches `propose_goal_plan`, and it is one of:
  (a) the date of a chip of the latest deadline offer, answered in the
  user's latest message; (b) a full, real date, `dd/mm/yyyy` or
  `yyyy-mm-dd`, the server reads in that message; (c) else the date the
  server keeps in the goal slot, for the same goal as the call, or kept
  before any goal was named, which only a new goal takes: a stored goal
  keeps its own date. Anything ambiguous in the latest message closes the
  deadline rather than guessing, and it is asked again: the answer of an
  older deadline offer, two different dates, a date shape that is no real
  full date (31/02/2027, 15/8, 15/08/27, and "1/2" as well), or a relative
  date ("8 tháng nữa", "tháng sau", "hôm qua", "Tết"). A closed deadline
  also clears the slot's date, and so does a call left without one, so an
  old date never comes back. A chip tapped in answer to the deadline
  question just asked, with no plan asked for yet, is kept in the slot, so
  a later call finds it through (c). A typed date counts only in the turn
  that asks for the plan, since its message may name another goal: in a
  turn without a plan, any other deadline the user gives, a typed date
  other than the stored one, an invalid date, two dates or a relative date,
  drops the stored date, so it is asked again; the stored date typed again
  keeps it. The rule is checked over every single and paired part of a
  message against every slot, for a call and for a turn without one, with
  each guard mutated.
- **The goal chips.** This amends "the model names it by `goal_id`" of the
  previous addendum. `propose_goal_plan` called without a name or an
  amount asks which goal: the tool first checks the current plan (409 as
  before), then answers with chips the server reads, the owner's goals in
  progress, newest first, at most four, and "Tạo mục tiêu mới". The goal
  the current plan names comes first and, when that plan set money aside,
  offers two chips, "Tiếp tục <tên>, đã để dành X" and "Tiếp tục <tên>,
  chưa để dành", X being the plan's `savings_target` as the server reads
  it. Each goal chip answers with a token, "(mã mục tiêu N)" or "(mã mục
  tiêu N, đã/chưa để dành)". Without a goal in progress the tool asks for
  the new goal instead. Goals of one name are told apart by their id.
- **The pick is the user's.** As for wallets (ADR 0014), the chat service
  drops every `goal_id` and `saved_previous_target` the model sends and
  fills them from the user's tap on the latest goal offer; a token from an
  older offer or one the offer did not hold is no pick. The pick holds until
  a plan is proposed from it, the next offer or a confirmed goal plan, so
  after "Hoãn lại" a call without a goal offers the chips again. A goal
  tapped in the turn's own message wins over any name or amount the model
  sends: the server reads that goal. In a later turn, a goal of another name
  is one the user asked for since, and the pick is not applied. A tap on "Tạo mục tiêu mới" is remembered the same way, through
  the argument `new_goal`, which only the server sets and the schema sent to
  Gemini leaves out, so the chips are not offered again. A goal past the
  first four is reached by its name.
- **A goal named like one in progress.** This redefines "updating a goal of
  the same name": a new goal whose name equals the name of a goal in
  progress, case and spacing aside, is not proposed at once. The tool offers
  "Dùng mục tiêu có sẵn <tên>", which uses the stored goal with its own
  amount and date, and "Tạo mục tiêu mới cùng tên". The amount or the date
  of a stored goal changes on the goals screen, not in the chat.
- **A goal plan answers in the server's words.** The reply to a
  `propose_goal_plan` call is the server's: the sentence of
  `REASON_MESSAGES` as it is, the question of the goal chips, the question
  for a new goal, or one line above the plan's chips, whose caption carries
  the figures. The model does not explain that result, so no figure outside
  the tool result and the user's message reaches that turn. The receipt of
  `confirm_goal_plan` is still explained by the model.
- **The prompt.** `finance-assistant-v5` adds a section of 35 lines on the
  goal flow: telling a goal from a purchase, the deadline chips, the amount
  in words, calling the tool without a name for the goal chips, no goal id
  or saved flag of its own, no `confirm_goal_plan` without the tap token,
  nothing written for "Hoãn lại", and planning first without a current
  plan. The prompt grew from 8,157 to 10,291 characters.

Known limits:

- **Review status.** An adversarial review (Codex) ran on each round of the
  deadline rule and approved none: every round found another way a date
  could reach `target_date` or a stale date could stay. The findings of the
  last rounds were fixed, but the last fix, a typed date in a turn without
  a plan dropping a different stored date, was not reviewed. Two findings
  were declined: goal slots written by an older version (the `goal` key
  never shipped before this rule) and a stored goal using its own date
  (that date changes only on the goals screen).
- **Every date is shown before it applies.** Whatever the rule misses, the
  date of a proposal is in the caption the server writes above the plan's
  chips, as each deadline chip shows its date in its label, so the user
  checks it before tapping; nothing is applied without that tap.
- **"Hoãn lại" in the chat does not cancel.** The tap clears the goal slots
  and writes nothing: the chat does not call `cancel_budget_plan_proposal`,
  so the proposal stays `ACTIVE` until it expires or goes stale. This
  departs from "Cancelling uses `cancel_budget_plan_proposal`" above and
  from the acceptance of the proposal work, where cancelling sets the
  proposal `CANCELLED`; the chat path of cancelling is left to the flow
  tests (DAN-25).
- Whether Gemini follows the new section is untested: that it asks the
  deadline with `months_ahead`, refuses relative dates and calls the tool
  without a name for the goal chips. Its `target_date` is never used, so a
  wrong copy only costs a question asked again. The tests drive a scripted
  model, and the flow tests against real Gemini and the Java end-to-end
  tests of the flow are left to DAN-25.
- The prompt `finance-assistant-v5` still asks the model to copy the
  `YYYY-MM-DD` of a deadline chip into `target_date`, though the server no
  longer uses the model's date. The rule is left so the prompt's version
  does not change; dropping it is a later prompt change.
- **The deadline is closed, not understood.** The server reads only full
  dates and its own chips, and recognizes date shapes and common relative
  forms to close them. A deadline the user puts in other words, or a
  message that mentions a relative date for another reason, is asked again
  with the chips. The list of relative forms is not complete: a form it
  misses ("cuối hè") is not read, so it never becomes a `target_date`
  itself and the deadline is asked again, unless the slot already holds a
  date the user gave before, which then still applies: never a date of the
  model's.
- Whether the longer prompt still benefits from Gemini's implicit caching
  was not checked.
- **What reaches Gemini (DAN-36).** The `goal` slot reaches the model with
  the other slots: the goal's name, its amount source and its date, all of
  which the user said in the chat; `base_amount` is a figure the user gave
  and may be their income. The receipt of `confirm_goal_plan` is sent to
  the model to explain (`_explain_result`), with the figures the database
  wrote.
- **A pick lives in the replayed history.** The pick is read from the last
  12 messages the chat replays (ADR 0010), not stored on the session, since
  the saved flag ("đã để dành") is not kept across turns. After about six turns without a plan proposed,
  the offer leaves that window: the pick, a stored goal with its saved flag
  or "Tạo mục tiêu mới", is forgotten as a whole and the chips are offered
  again. A goal is never bound without the user's tap, and never without
  its flag.

## Addendum (2026-12-13): resuming and reopening a conversation

- **The chat resumes the latest conversation.** Opening the chat reads
  `GET /chat/sessions?limit=1` and continues the most recently updated
  session, with its messages, chips and slots, so a goal asked half way is
  not lost. A session is created only when the user has none, or when the
  list cannot be read: the composer is never locked by the history.
  "Cuộc trò chuyện mới" still creates a session.
- **The history button lists every conversation.** It reads pages of 20,
  newest first, and reads the next page when the end of the list comes into
  view, until `offset + items` reaches `total`. Picking a row reopens that
  session once its history is read; nothing can be sent before. An answer
  still in flight for the session the user left is dropped on arrival (the
  server stores it on its own session). Coming back to that session waits
  for the answer before its history is read, so the answer is shown. A row that moved up between two pages is listed
  once; a session that moved above the rows already read shows next time.
- **A row is told apart by** the goal name in its slots, else the first line
  of its first user message (`preview`, at most 80 characters), else the time
  it last changed, in Asia/Ho_Chi_Minh. `preview` is an optional field of the
  list only, read by embedding the first user message in the same PostgREST
  query: no migration. If the embedding fails the list is read without it.
- **No reply is raw JSON.** When the model cannot put a tool result into
  words, the user reads a server sentence without figures (RULES.md Rule 1).
  Any reply that is, or carries, JSON is replaced by that sentence before it
  is stored or sent, and a reply stored as JSON earlier is shown the same way.
  After a write that worked the sentence says it need not be sent again,
  since a repeated request carries a new idempotency key. A batch whose
  caption or chip is JSON is not shown: the user is asked to say it again.

## Addendum (2026-12-13): the goal cost tool, built and switched off

`estimate_goal_cost` (`backend/app/infrastructure/ai/grounding/goal_cost.py`,
the handler in `backend/app/api/v1/chat_tools.py`) is built as option A and
is **off**. It changes nothing above; where DAN-22 asked for more than this
ADR allows, this ADR won. Rules this ADR left open or that change it:

- **No items, no price levels.** DAN-22 asked for a list of items with a
  price range, a unit and a source each, and for "tiết kiệm / trung bình /
  tự nhập" chips. The result is the Grounded Result as it came: its text,
  its `searchEntryPoint` as `search_entry_point`, the sources (URL, title)
  and `fetched_at`. No price is parsed, so there are no item chips; the user
  types the goal amount, which reaches `propose_goal_plan` as the
  `target_amount` it already takes. No third amount source and no sum are
  added, and `propose_goal_plan` does not change.
- **"A price without a source is dropped" withholds the result.** The text
  may not be modified, so a price cannot be cut out of it. An amount of
  money is a number with a Vietnamese unit, with or without marks (đ, d, ₫,
  đồng, VND, k, nghìn, ngàn, triệu, tr, tỷ, củ, and shorthand such as 1tr2
  or 2k5, and unmarked cu, do, do la, ti), a currency word (đô la, dollar, euro, yên,
  baht, nhân dân tệ…), a currency symbol (also S$, HK$ and $300k) or a
  currency code, alone or as a range ($30–400 and $1.2M–1.5M are one
  amount; $.50 counts). Up to seven groups of three may be split by a dot, a
  comma or a space, narrow ones included (1 200 000). A support is valid
  when one of its chunk indices points to an existing chunk whose web URI is
  `http` or `https` with a plain host name and a valid port; a malformed URI
  is skipped. A segment names its part (0 when left out), and a part that is
  not shown (a thought, an image) covers nothing. The segment is placed by
  its UTF-8 byte offsets when the answer shows one part only and they fall
  on character boundaries and hold its
  text; else by its text, found exactly once: a text that appears twice
  covers nothing, since which occurrence was meant is unknown. Segments that
  touch or overlap are joined, so an amount split between two stays covered.
  An amount outside every valid segment withholds the whole result
  (`unsourced_amount`); a date or a count of nights or people does not. An
  answer with no valid support (`no_sources`), no text (`empty`), a finish
  other than `STOP` or none (`incomplete`), or blank or missing Search Suggestions
  (`no_search_suggestions`, which Google requires beside the result) is not
  shown either; each withheld answer
  is logged with its reason only, and an unexpected failure with its class
  and the file and line it came from, never its message. The sources listed are the chunks a valid
  support cites.
- **The query: a deliberate departure.** The goal slots hold no
  destination, people or nights, so the query is built from the tool's own
  arguments, not from the slots: `destination` (at most 80 characters),
  `people` (1 to 20), `nights` (0 to 60) and `travel_month` (`YYYY-MM`), with
  `extra="forbid"`. `destination` is the user's words as the model copies
  them, not raw chat text. It is NFC-normalized before any check, its length
  included, then holds only Latin (ø and ł too)
  letters with or without Vietnamese marks, digits, spaces, commas and
  hyphens, and is refused with a URL, an e-mail or "@", a line break, more
  than four digits in all (however they are grouped), more than eight words
  (split at spaces or commas),
  an amount of money (also once marks are stripped), words about the user's
  money or identity in Vietnamese or English (số dư, thu nhập, lương, tài
  khoản, mật khẩu, ngân hàng, số điện thoại, email or e-mail, tôi, họ tên,
  tên là, lương followed by a number, balance, salary, income, password,
  phone, account, bank, name), compared without
  marks and with spaces or
  hyphens inside them ignored, or text that `looks_like_injection` catches.
  `travel_month` takes ASCII digits only. A refused call searches nothing
  and the server answers, in Vietnamese, that it searches only by place,
  people, nights and month. The server writes the query from one
  template ("Chi phí tham khảo của chuyến du lịch <nơi đến> cho <n> người,
  <n> đêm, vào tháng MM/YYYY: …"). None of these fields is stored in the goal
  slots or `budget_slots`.
- **A grounding 429 is final.** `generate_with_fallback` takes an optional
  `may_fall_back`; grounding passes one that refuses a 429 or
  `RESOURCE_EXHAUSTED` and keeps the other reasons, so a 503 or a timeout
  still tries the second model. The chat keeps the default and still falls
  back on a 429 (DAN-26); a test holds both.
- **The server answers the turn.** As for a goal plan, the model does not
  explain the result: the reply is a server sentence with the fetch time and
  no figure, and the result lives only in the turn's tool call and the
  stored tool trace (`ai_chat_messages.tool_result`). The replayed history
  carries only that sentence, so the Grounded Result never reaches the chat
  model. Off, failed or withheld, the sentence asks the user to type the
  amount (a 429 says the searches are spent for now, as a per-minute limit
  answers 429 too).
- **Off by default.** `GEMINI_GROUNDING_ENABLED` must be `true`, `1` or
  `yes`, and a Gemini client must exist; `.env.example` sets it `false`.
  The tool is always declared, as the places tool is: off, it answers
  `not_configured` and the user types the amount. A search that cannot be
  built (the client fails to start) is off too, so the rest of the chat
  keeps working.
- **The prompt.** `finance-assistant-v5` gains three lines in the goal
  section: the tool may be called with the trip the user described, without
  name, balance or income, and only a typed amount counts afterwards. The
  prompt grew from 10,291 to 10,525 characters. The version tag is not
  bumped, since a test of the goal flow pins it.

The tool may be switched on only when **all three** of these hold, and none
does today:

1. **Plan gate: open.** No request has been sent with the project's key;
   the free tier still counts as without grounding.
2. **Terms gate: open.** Unchecked in particular: whether a server sentence
   above the result counts as interspersing content, whether withholding a
   whole result counts as modifying it, and the two-year limit on keeping
   Grounded Results in chat history, which nothing enforces: the tool trace
   lives as long as its message.
3. **Client gate: open.** The app renders `search_entry_point` (HTML) as
   Google requires. The Flutter client does not read the new fields yet;
   the library to render the HTML is not chosen.

Known limits:

- The amount pattern is a pattern: an amount in words ("năm trăm nghìn"), a
  unit it does not list, a number split from its unit or text in decomposed
  Unicode is not seen, and is then shown even without a source. The other
  way round, a count or a date next to a unit ("3D/2N", "2 triệu khách",
  "2027-03-15 300 USD") reads as money and can withhold a sound answer.
- A dot, an apostrophe or brackets are refused, so "TP. Hồ Chí Minh" must be
  written "TP Hồ Chí Minh"; refused, the server asks the user to say the
  place again.
- The request was never sent to the Gemini API: the tests use recorded
  shapes of `groundingMetadata`, and the declaration passed the SDK's check
  only.
- A place name in a script other than Latin is refused, and a person's name
  passes as a place name: nothing tells the two apart. "lương" alone is not
  refused, since it opens place names such as Lương Sơn. The word lists
  refuse what they name, not every way to say it: a statement about the
  user's money or name in other words still reaches the query.
- `strip_vietnamese_diacritics`, which `looks_like_injection` uses, leaves
  ư, ơ, ô, ê, â and ă as they are; the destination check strips marks on its
  own. The shared function is not changed here.
- On the free tier the query (place, people, nights, month) is sent under
  the unpaid terms described above.

## Left for later

- The goal slots, the deadline question and the system prompt of the goal
  flow (DAN-21, done: see the last addendum); the engine, `goal_plan_allocation` and their cross-check
  test (DAN-23); the reads of the engine's inputs, the table and column
  migration, the proposal and the confirming RPC (DAN-24); and the tests of
  the flow (DAN-25) work with typed amounts and need no price search.
- `estimate_goal_cost` (DAN-22) is built and off, waiting on both gates and
  on a client that renders Search Suggestions (see the last addendum).
- A goal plan at the start of a period, built from a newly declared income
  rather than from `carry`, is not designed.
