# Confirm a proposal the user tapped

Date: 2026-11-30. Status: accepted.
Release blocker (f) of `docs/large-purchase-rebalance/README.md`;
migration `202611300002_confirm_budget_plan_proposal.sql`. Builds on
ADR 0013 (a proposal is untrusted input) and ADR 0014 (source wallet).

The chat confirm tool used to take a plan, a price, a group and a wallet
from the model, recompute the cut in Python and send the allocations to
`rebalance_plan`. Nothing tied that write to the preview the user saw, or
to a tap: the model could confirm on "mua luôn" with figures it chose.

**The tool names a proposal, nothing else.** `confirm_and_rebalance_budget`
takes `proposal_id` and `option_id` (`APPLY` or `APPLY_BELOW_FLOOR`). The
price, wallet, category, group, description and day come from the stored
proposal. The handler reads nothing and computes nothing: it calls
`confirm_budget_plan_proposal`. It no longer takes or offers a wallet, so
ADR 0014's wallet rules now apply to `propose_rebalance` only.
No chat tool calls `rebalance_plan` or `POST /budget-plans/{id}/rebalance`.
ADR 0016 later removed the route and closed the function to every client.

**Evidence of the tap.** The apply chip of a proposal answers
"<label> (mã đề xuất <proposal_id>/<option_id>)", and the result carries
the chips as a question, so the client renders and sends them as it does
wallet chips. The server writes that question from the review: the floor
shortfall first when there is one, then the item, the exact price, the
wallet, the planning group and the daily allowance before and after for the
days left. The category is not named: the chat rarely sets one, and naming
it would need another read. The user therefore
sees the terms a tap approves whatever the model's reply says. The chat service always sets `confirmation_message_id` to the
user message stored for the turn, whatever the model sent. The RPC accepts
it only if the message is the caller's, from the user, written after the
proposal, in the proposal's chat session when it has one, and contains the
whole token `(mã đề xuất <proposal_id>/<option_id>)` of that option. A typed "mua luôn" has no token. The
user can still type or paste the token: that is the user's own consent,
which is what the check is about; the model cannot write a user message.
Below the survival floor only `APPLY_BELOW_FLOOR` is consent, and outside
it only `APPLY`; the other is `22023`.

**Proposal claim.** `claim_budget_plan_proposal(id, kind, key,
fingerprint)` is the shared gate; the RPC that applies a GOAL proposal
(DAN-24) calls it instead of copying it. Before the finance revision row
it locks every row a tracked write locks before its statement trigger
reaches that row: the plan, the plan's allocation rows (a direct allocation
update), the proposal's wallet and category and the owner's profile (a
transaction write locks them in its guard and balance triggers). Then it
locks the revision row and the proposal, all before comparing anything. A
confirmation and a write of the same user therefore queue instead of
deadlocking. The clock is read once after the last wait (`checked_at`, from
`clock_timestamp()`): the expiry and the day are checked at that moment, and
E and the purchase are computed and dated at it, so a wait across the
expiry or midnight is refused instead of applied with the transaction's
start time. Nothing after the claim waits on a row it does not hold.
Then it looks the key up among the owner's events: the same fingerprint
returns the stored receipt, even past the TTL or after the proposal was
applied; another one is `PT409`. Without a receipt it
refuses with `PT409` an applied, cancelled or expired proposal, another
Vietnam day than the proposal's, a plan that is not open or at another
version, and a revision other than `source_revision`. A proposal of
another kind is `22023`, another user's is `42501`. It is
`SECURITY INVOKER` and no client role may execute it; it runs as the owner
of the applying RPC.

**Idempotency.** `budget_plan_events` gains `request_fingerprint`: the
SHA-256 of the kind, the proposal id and the option id, computed in the
database. The evidence is left out, so tapping the same chip again in a new
message replays. The chat used to key a writing tool by the user message
(B2); a tap repeated after a lost response then got a new key. The confirm
tool's key is now derived from the proposal id, so the repeat replays the
receipt. A proposal is applied at most once whatever the key (B1): an
`APPLIED` proposal is `PT409`.

**Everything is recomputed in the database.** The stored options are
untrusted (ADR 0013). The RPC computes R from E exactly as the shared
adapter does (the owner's expenses from 00:00 of the start day in Vietnam
up to now, less the marked fixed expenses up to `fixed_expenses`), reads
the plan's groups on the proposal's day, the floors from the category
limits of the plan's month (B6), and runs the cut of `propose_rebalance`
step for step, with `ROUND` for `quantize_money` (both round half away
from zero). The floor flag, the allocations, the daily allowance after the
cut and the unallocated money must equal the option the user tapped; any
difference, a cut the engine would refuse, or `A < 0` is `PT409` and
nothing is written. The new result is never applied in place of the one
the user saw. The wallet, which the revision does not track, is checked
again: the owner's, not archived, held `FOR SHARE`.

**What is written.** One transaction of the proposal's amount, wallet,
category and description; the new daily amounts from the proposal's
`local_date` on, never `CURRENT_DATE`; `actual_spent` on the row of the
proposal's `group_key` dated that day, the row the cut read, never on the
first allocation's group (B4); the
plan version, daily allowance and `REBALANCED`; one `PURCHASE_CONFIRMED`
event with the key and fingerprint; the proposal `APPLIED` with
`applied_event_id`. A proposal's amount is above zero by its check, so the
chat never reaches the `purchase_amount = 0` branch of `rebalance_plan`.

**Direct writes (B18).** `budget_plan_events` was already closed to
clients (ADR 0013). `budget_plans` and `daily_allocations` were left
writable by their owner, because plan creation and `expire_overdue` wrote
them with the user's JWT. ADR 0017 closed them too: those two writes are now
checked functions. A write to either table still raises the finance
revision, so a proposal read before it is `PT409`.

**The prompt (B8).** An intent to buy ("mua luôn", "chốt mua", "dự định
mua") calls `propose_rebalance`. The confirm tool is called only when the
latest user message is a tapped apply chip, and its ids are copied from
it. `SYSTEM_PROMPT_VERSION` is `finance-assistant-v4`.

**Known limits.** The parity of the SQL cut with the Python engine is
proven on the figures of the README example and the envelope case of the
SQL test, not on random inputs; a rounding difference would refuse a
valid proposal with `PT409`, never apply a wrong one. A group without an
allocation row on that day, such as `other`, gets no `actual_spent`, as
before. `BudgetPlanService.create_proposal()` now handles purchase reviews.
Wallet chips stored with old confirm turns are no longer restored with the
conversation. A chip the client marked answered stays disabled after a
failed send; re-enabling it is client work. The lock order is argued, not
tested: what two real concurrent sessions do, deadlocks included, is
DAN-19. One cycle stays possible: a transaction marked as a fixed expense
of the same plan, on the same wallet, locks the wallet before the plan,
while `rebalance_plan` and this claim lock the plan first; the existing
writers already disagree, so no order fits both. The loser gets a deadlock
error and writes nothing. `create_budget_plan_proposal` locks the revision
before the wallet (DAN-15) and can deadlock with a transaction write the
same way.

Validation on 2026-11-30: the local e2e stack (Supabase PostgreSQL 17.6)
applied every migration and ran the `sql/` checks, including
`confirm_budget_plan_proposal_test.sql`. Removing the revision check of the
claim or the comparison with the stored option each failed that file. The
figures it expects are pinned to the Python engine by
`TestTheDatabaseCutMatchesTheEngine`.
