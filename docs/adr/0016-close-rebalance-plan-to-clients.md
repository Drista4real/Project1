# Close rebalance_plan to clients

Date: 2026-12-06. Status: accepted.
Migration `202612060001_close_rebalance_plan.sql`. Follows ADR 0015, which
moved the chat to `confirm_budget_plan_proposal`.

`rebalance_plan` writes the cut, the price, the wallet and the day its caller
sends. After ADR 0015 no chat tool called it, but two paths still did, both
with the user's own JWT and no proposal behind them:
`POST /api/v1/budget-plans/{id}/rebalance`, and PostgREST's
`/rest/v1/rpc/rebalance_plan`, since `authenticated` kept EXECUTE. On the
local e2e stack, a signed-in user set their own daily allowance to 1.00 this
way, with HTTP 200. That is the client-built cut ADR 0013 and ADR 0015 closed
for the chat.

**Closed, not kept.** We looked for a legitimate caller before revoking. The
API route was the only caller in the backend. `confirm_budget_plan_proposal`
names `rebalance_plan` only in a comment and writes the plan itself. No other
function in the migrations calls it. The Flutter app never called the route:
`envelope_rebalance_sheet.dart` and `CategoryEnvelopesService.rebalance`
change category limits in `budgets`, which is another feature. So the route
is removed with the code only it used, and EXECUTE is revoked from PUBLIC,
`anon`, `authenticated` and `service_role`. `service_role` goes too because
nothing calls the function any more. The body is unchanged, and the owner and
the admin roles of the SQL editor keep EXECUTE.

**Every apply goes through a proposal.** A purchase is applied only by
`confirm_budget_plan_proposal`, which runs `claim_budget_plan_proposal`
first and recomputes the cut from the stored proposal the user tapped. The
goal plan (DAN-24) reuses the same claim. A zero-purchase rebalance, the
`REBALANCED` branch of `rebalance_plan`, has no client path left. A future
one needs its own proposal kind and confirming RPC, not a reopened grant.

**Considered: dropping the function.** Revoking keeps the forward migration
to a single statement and leaves the drift check comparing a known body. A
later migration may drop it once nothing refers to it.

**Tests.** `rebalance_plan_closed_test.sql` checks that no role PostgREST can
become may execute the function, and that `anon`, `authenticated` and
`service_role` are stopped by the grant, not by the body.
`SecurityDefinerIT` shows that a plan's owner gets 403 through PostgREST and
nothing is written, and `BudgetPlanIT` shows the API route answers 404 or
405. The guarantees the old route tests proved (stale version, single write,
replay, replay after the version moved, stranger, missing key, missing
wallet) are checked on the confirm path by
`confirm_budget_plan_proposal_test.sql`.

**Known limits.** Re-running an older migration that grants it, such as
`202611240001_sync_rebalance_plan.sql`, reopens it. `budget_plans` and
`daily_allocations` stay writable by their owner (ADR 0015, B18). Plan
creation and `expire_overdue` write them with the user's JWT, so a client
can still edit its own projection directly. Such a write raises the finance
revision, so it never confirms a proposal and makes every pending one
`PT409`. Closing those tables is a separate decision.

Validation on 2026-12-06: the local e2e stack (Supabase PostgreSQL 17.6)
applied every migration and ran the `sql/` checks, then the Java suite (83
tests) passed. The same day the migration was applied to the hosted project, with
the six pending before it, and recorded with `migration repair`.
`check_function_drift.py` against a reference built from every migration
reported no difference, and `rebalance_plan` keeps EXECUTE for its owner
only.
