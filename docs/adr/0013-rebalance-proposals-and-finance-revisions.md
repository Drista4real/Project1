# Rebalance proposals and finance revisions

Date: 2026-11-29. Status: accepted.
Release blocker (d) of `docs/large-purchase-rebalance/README.md`;
migration `202611290001_budget_plan_proposals.sql`.

A user who previews a rebalance must later confirm exactly what they saw,
and a confirmation must notice that the data behind it changed. A plan
version alone cannot tell: an expense recorded elsewhere changes E without
touching the plan.

**Finance revision.** `public.finance_revisions(user_id, revision)` holds one
counter per user. Statement-level triggers `AFTER INSERT`, `UPDATE` and
`DELETE` on `transactions`, `budgets`, `categories`, `budget_plans` and
`daily_allocations` raise it. The owner of a `daily_allocations` row is read
through `budget_plans`. The migration gives every existing user a row at 0;
a user created later gets one from the first write or proposal. `accounts`
is not tracked because E does not read wallet balances; the confirming RPC
checks the wallet's owner instead.

The triggers read transition tables, so a statement raises a counter at
least once whatever the number of rows, never once per row: creating a plan
writes its allocation rows in one statement. The counter only grows, and it
may grow by more than one for a statement: `INSERT ... ON CONFLICT DO
UPDATE` fires both the INSERT and the UPDATE trigger, and an UPDATE that
writes back the old value still counts. Only users still in `auth.users`
are counted, so the cascade that deletes a user never inserts a counter the
foreign key would refuse. Any change on a tracked table raises the counter,
even one E does not read, such as a category icon. A spurious conflict costs
a new preview; a missed one would apply a stale proposal.

**System categories.** A category with `user_id IS NULL` is seen by every
user, so changing one raises every user's revision. A batch edit of system
categories therefore costs one upsert per user and trigger firing, not one
per row and user. A single global revision was rejected: it would need a
second counter in every comparison. If the user count grows large, editing
system categories becomes a heavy write; it is an administrative change,
rare by design.

**Proposal.** `public.budget_plan_proposals` stores one previewed rebalance.
`kind` is `PURCHASE` or `GOAL`; both kinds share the options shape, the TTL,
the request fingerprint, the cancel function and the unique key
`(user_id, idempotency_key)`. Each option has an `option_id`, an `action`
(`APPLY` or `CANCEL`), a label, `floor_acknowledgement_required`, the
allocations, the daily allowance after the cut and the unallocated money.
Below the survival floor the apply option is `APPLY_BELOW_FLOOR`, so a tap
on it shows the user saw the warning, and the row carries
`floor_acknowledgement_required`. `plan_id` is required for now; a GOAL
proposal that creates a new plan (DAN-24) may need a forward migration that
makes it nullable. The foreign keys reference `bigint` ids; the types of
`accounts`, `categories`, `ai_chat_sessions` and `budget_plan_events` were
read from the live database before writing it.

A proposal expires ten minutes after it is written, or at the end of its
Vietnam day (`Asia/Ho_Chi_Minh`), whichever comes first. `expires_at` holds
both, and the database computes it from its own clock, never from the
caller. The `EXPIRED` status is set when a proposal is next used, not by a
job: an `ACTIVE` row past `expires_at` is expired whatever its status says.

**Who writes a proposal.** The issue asked for an owner `INSERT` policy and
for revoking `INSERT` from `authenticated` on the same table (B18); both
cannot hold. The owner only `SELECT`s, and `anon` and `authenticated` lose
`INSERT`, `UPDATE` and `DELETE` on `budget_plan_proposals`,
`finance_revisions` and `budget_plan_events`. A proposal is written by
`create_budget_plan_proposal`, a `SECURITY DEFINER` function with an empty
`search_path` that `anon` cannot execute. It checks that the plan, wallet,
category and chat session belong to the caller, that the plan is open, that
`plan_version` and `source_revision` are current and that the day is
today's in Vietnam; a mismatch is `PT409`. The revision is compared under a
row lock: the function first inserts the caller's row at 0 if it is
missing, then reads it `FOR UPDATE`, so a user without a row cannot have a
concurrent write create one at 1 behind an unlocked comparison with 0. It
sets the owner, the status and the expiry itself. A repeated key returns
the stored row for the same request fingerprint and is `PT409` for another
one, or when that row is `ACTIVE` past its expiry, so a retry never hands
back an expired proposal as valid. Two calls racing with the same key meet
the unique constraint through `ON CONFLICT DO NOTHING` and the loser
applies the same fingerprint rule; a unique violation never reaches the
caller.

**A proposal is untrusted input.** The backend calls that function with the
user's JWT, so a user can call it directly with any options or amount for
their own plan. The stored options, digest and amount prove nothing about
who computed them. The digest only detects a change to a stored row. The
confirming RPC (DAN-17) must therefore recompute the allocation, the
envelope check, the wallet and E inside the database transaction, and
compare the result with the stored proposal; it may never apply the stored
options as they are.

**Cancel.** `cancel_budget_plan_proposal` sets `CANCELLED` on the caller's
`ACTIVE` proposal and writes no finance data. An `ACTIVE` proposal past its
expiry becomes `EXPIRED` instead and is returned without an error: it can no
longer be applied, which is all the user asked for. Cancelling a cancelled
or expired proposal returns it as it is; an applied one is `PT409`.

**One E for both paths.** The simulation and the proposal read E through
the same adapter with the same filters: the owner's expenses dated inside
the plan window, from 00:00 of the start day in Vietnam up to the preview
moment, less the marked fixed expenses up to `fixed_expenses`. E has no
`created_at` bound. `created_at` is stamped by the database clock, which
can run ahead of the API host's or be set in the future, so a bound taken
from the host's clock dropped committed expenses: with it the simulation
saw a larger R than the proposal on the same ledger, and a purchase close
to R could be affordable on one path and `INFEASIBLE` on the other. This
replaces the `created_at` bound of the ADR 0009 amendment, which waited for
the finance revision. The pages of E are kept consistent by that revision
instead, together with every other input, as the next paragraph describes.
Every path that reads a result's inputs therefore reads `finance_revisions`:
the simulation (`simulate_purchase_impact` and `POST
/budget-plans/{id}/purchase-impact`), `review_rebalance` behind
`propose_rebalance`, and `propose()`, which only the old confirm tool
`confirm_and_rebalance_budget` calls.
Apply `202611290001` before deploying the API. Without the table the
repository raises `TransactionError(503)` with the message "Hệ thống chưa
sẵn sàng cho tính năng này, hãy thử lại sau."; an HTTP endpoint such as
`purchase-impact` answers 503 with it, and a chat tool turns it into a
failed `ToolOutcome` carrying that message, not an HTTP 503.

**Read consistency model.** A simulation or proposal result rests on the
current plan row, today's daily allocation of its groups, E over all its
pages and the envelope limits from `budgets` and `categories`; all of them
are tracked by the finance revision. `read_stably` in the budget service
reads the revision, then every one of those inputs, then the revision
again, and reads all of them again when it moved, so a rebalance or an
expense committed among the reads never pairs an old plan or old groups
with a new E; an error raised from such a mix is not trusted either. After
three reads that each saw a write it refuses with `INSUFFICIENT_DATA` and a
message saying the data is changing, distinct from missing data. The
simulation, the proposal returned to the confirm tool and the stored
proposal all use it; the adapter of E reads no revision itself. The stored
proposal adds a second layer: its revision was read by the tool before any
input, and `create_budget_plan_proposal` compares it again under a lock on
the revision row, as the next paragraph explains. Not protected here: what
two real concurrent sessions do between these reads and the lock, which
DAN-19 tests against PostgreSQL; inputs that move with time rather than
writes (see Known limits); and wallets, which no result reads.

**The tool.** `propose_rebalance` reads the revision, then fixes the moment
E is read at, then reads R once from the shared balance adapter, and only
then calls the function that stores the proposal. Every expense inside E's
window, dated in the plan window and not after the preview moment, that
was committed before the revision is read is therefore in E. A write
committed after that read but before the function locks the revision row
has raised the revision, so the function answers `PT409`. A write whose
trigger reaches the revision row after the lock waits for the proposal to
commit; the proposal is stored and becomes stale when the write commits,
and the confirming RPC must refuse it by revision. The tool derives both
the simulation verdict and the cut from that one R. It writes the proposal
row and no transaction, allocation or event. A purchase
that leaves A < 0, or a cut that would break a category limit, is
`INFEASIBLE` with its reason in the result; no row is written, because there
is no option to apply or cancel. `INSUFFICIENT_DATA` stays an error. The
enum of `simulate_purchase_impact` does not change.

**Known limits.** The assistant's closing reply is only asked to use the
figures in the tool result; no check compares its text with the result.
This is the existing behaviour of `ChatService._explain_result` for every
tool, `simulate_purchase_impact` included, and the tool does not change it.
The chat sends a new key with every call, so a retry after a lost response
can leave several `ACTIVE` proposals for one purchase. They are not
replaced; each expires within ten minutes, and the confirming RPC (DAN-17)
must check status, expiry and revision of the one the user tapped. An
`INSERT ... ON CONFLICT DO UPDATE` on a tracked table fires both statement
triggers, so it raises a revision twice: one more write and one more wait
on the revision row per owner it touches, and on a system category one more
upsert per user. Reading a result's inputs costs two revision reads per
attempt and, while writes keep landing, up to three attempts; a user who
writes continuously during a preview gets `INSUFFICIENT_DATA` instead of a
number. A preview is not free of writes: choosing the current plan calls
`expire_overdue`, which can set an overdue plan's status to `EXPIRED`
during the preview, as every path that chooses the current plan does; the
preview writes no transaction, allocation or event. That status write
raises the revision, so the read around it is simply repeated once. E itself
moves with time and not only with writes: an expense dated a few minutes
ahead enters E once the preview moment passes it, without a new revision,
so the confirming RPC must recompute E rather than trust the revision
alone. The revision check is exercised against one database session at a
time; two real concurrent sessions are DAN-19.

**Left for later.** `simulate_purchase_impact` still returns
`source_revision` as null; DAN-17 or DAN-24 fills it. The chat session id of
a proposal stays null until the turn passes it to the tool. The confirming
RPC, the wallet collection and the client chips belong to DAN-15, DAN-17 and
the frontend. DAN-19 covers what needs real concurrency: the call that loses
the `ON CONFLICT DO NOTHING` race on a key, and the backfill racing a write
or a new user while the migration runs.

Validation on 2026-11-29: the e2e stack applied every migration and ran the
`sql/` checks, including `budget_plan_proposals_test.sql`, on Supabase
PostgreSQL 17; that file also re-runs this migration to prove it idempotent
and backfilled. The Java suite passed 87 of 87, `BudgetPlanProposalIT`
included. Removing the revokes, the `daily_allocations` triggers, an empty
`search_path`, the backfill, the insert before the revision lock or the
expiry check of the cancel function, or the UPDATE branch of the trigger
function each failed those checks. Fixing the moment before reading the
revision, putting the `created_at` bound back on the simulation, or
guarding only E with the revision while the plan and its groups are read
outside it failed the unit tests, which stamp created_at apart from the
host's clock and race a rebalance between the plan read and E. On the hosted
project the trigger function reads `auth.users` with its owner's rights;
that read was not exercised there.
