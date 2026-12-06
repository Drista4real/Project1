# Plan tables are read-only to clients

Date: 2026-12-06. Status: accepted.
Migrations `202612060002_budget_plan_write_rpcs.sql` and
`202612060003_plan_tables_read_only.sql`. Follows ADR 0016, which closed
`rebalance_plan`, and finishes what ADR 0013 and ADR 0015 began: a plan's
allocation changes only through a checked database function.

`202611010001` gave `anon` and `authenticated` every privilege on
`budget_plans` and `daily_allocations`, with a `FOR ALL` policy for the
owner. So a signed-in user could set any allocation, status or version with
their own JWT through `/rest/v1`, with no proposal and no tap behind it. On
the local e2e stack, before this change: `PATCH /rest/v1/daily_allocations`
set a day's food allocation to 9,999,999 (200), `PATCH /rest/v1/budget_plans`
set `status=REBALANCED, plan_version=99, daily_allowance=1` (200), and
`POST`/`DELETE` created and removed plans and rows (201/200). The API then
served the edited figures. `budget_plan_events` was already closed to
writes (`202611290001`).

**Decision.** Clients may only read the three tables: `anon` has no
privilege, `authenticated` has `SELECT`, and each table has one
`*_select_own` policy `FOR SELECT TO authenticated`. Every privilege is
revoked, `TRUNCATE`, `TRIGGER` and `REFERENCES` included, at table and
column level. `service_role` keeps its grants: it is a server-only key the
API does not use.

**Who writes each table.** Only `SECURITY DEFINER` functions with
`search_path = ''` that read the owner from `auth.uid()`:

| Table | Writer | What it writes |
| --- | --- | --- |
| `budget_plans` | `create_budget_plan` | a new plan, `ACTIVE`, version 1 |
| `budget_plans` | `expire_overdue_budget_plans` | `EXPIRED` on the caller's overdue open plans |
| `budget_plans` | `confirm_budget_plan_proposal` | version, daily allowance, `REBALANCED` (ADR 0015) |
| `daily_allocations` | `create_budget_plan` | every day of every planning group |
| `daily_allocations` | `confirm_budget_plan_proposal` | the cut and the day's actual spend |
| `budget_plan_events` | `confirm_budget_plan_proposal` | the audit event |

The API's two direct writes became the first two functions. Plan creation
calls `create_budget_plan`. Listing open plans calls
`expire_overdue_budget_plans`, which takes no date: it uses the database's
`Asia/Ho_Chi_Minh` day, so no caller can expire a plan early. Both are closed
to `anon` and granted to `authenticated` and `service_role` (B13).

**The database computes the allocation at creation.** Keeping the old
creation path behind a function, with the API sending the rows the Python
engine built, would still let a client choose any allocation for a new plan.
So `create_budget_plan` takes only the setup answers: title, income, fixed
expenses, savings target, optional survival floor, group ratios, duration,
start date and idempotency key. It checks them against the API's bounds,
keeps every day of the plan, with the day of margin the API reads around
it, inside the years 1 to 9999 Python can read (no client can delete a plan
the API cannot read), and computes the plan and every daily row itself, with the rules of
`compute_plan_totals`. Group totals and daily amounts are rounded half away
from zero, the last group takes the remainder of the split, and the last day
takes the remainder of its group. Divisions run at scale 20, so a large
amount is not rounded twice. A plan is inserted with its rows in one
transaction, and a repeated key returns the stored plan, also when two
requests race on it (`ON CONFLICT` on the existing
`(user_id, idempotency_key)` constraint). The API then reads the groups it
returns from the stored first and last day, so a request that lost such a
race shows the plan that was stored, not its own answers.

**Considered.** (B) A function that takes the Python rows and checks them.
To be exact it must recompute the same figures, so it is more code and no
stricter. (C) A check that the rows only sum to the spendable budget. That
still lets a client put the whole budget on one day. Both were rejected.

**No cancel or delete path for clients.** There never was one. The status
`CANCELLED` exists in the check constraint but nothing writes it. A plan is
deleted only by cascade when its user is deleted, or by an admin. A future
cancel is a new checked function, not a reopened grant.

**Known limits.**
- The setup answers are the user's word, as through the API before. Income
  is not checked against wallets, any start date is accepted, and plans may
  overlap (ADR 0012 picks the current one).
- The rules live twice: Python for `/preview` and the API's own refusal of
  an unfunded plan, SQL for the stored plan. `BudgetPlanIT` compares the
  stored plan and every daily row with `/preview` over nine inputs that are
  hard to round, and `budget_plan_write_rpcs_test.sql` pins the figures.
  Changing one side without the other fails these tests.
- A spendable budget so small that a last day would be negative, such as 0.15
  over 7 days, is refused whole with 422 by the row's check constraint. By
  reading the old code, the plan row was inserted before its rows there, so
  the same input left a plan without allocations.
- Re-running `202611010001` by hand recreates its `FOR ALL` policies, but it
  grants no table privilege, so the revoked grants still refuse every direct
  write. It does grant EXECUTE on `rebalance_plan` back to `authenticated`,
  which reopens ADR 0016's path, as re-running `202611240001` does. Replaying
  an older migration needs `202612060001` and `202612060003` applied again,
  and `rebalance_plan_closed_test.sql` and `plan_tables_read_only_test.sql`
  run against the database.

**Deploy order.** Apply `202612060002`, deploy the API that calls it, then
apply `202612060003`. An API older than this change still writes the tables
directly, so its plan creation and expiry fail once the grants are gone.

**Tests.**
- `plan_tables_read_only_test.sql` checks the catalog: no write privilege at
  table or column level, `SELECT` only for `authenticated`, nothing for
  `anon` or `PUBLIC`, and only `SELECT` policies. It also checks that every
  direct `INSERT`, `UPDATE`, `DELETE` and `TRUNCATE` by the owner or `anon` is
  refused with `42501` and changes nothing, that the owner reads only their
  own rows, and that another user cannot expire the owner's plan.
- The `ON DELETE SET NULL` of the fixed expense marker moved to that file,
  run as the database. `FixedExpenseMarkerIT` now proves a client cannot
  delete the plan.
- `PlanTablesReadOnlyIT` shows the same refusals through PostgREST, 403 when
  signed in and 401 when signed out, and that both functions still write for
  the owner.
- The B18 check in `confirm_budget_plan_proposal_test.sql` writes its
  allocation as the database, since a client no longer can.

Validation on 2026-12-06: on the local e2e stack (Supabase PostgreSQL 17.6),
every migration and `sql/` check passed, the backend checks passed (1144
tests), and so did the Java suite (95 tests). The hosted project is not
migrated yet.
