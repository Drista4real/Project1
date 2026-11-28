# Current budget plan

Date: 2026-11-28. Status: accepted.

Live data held twelve `ACTIVE` plans of one owner, forming 34 overlapping
pairs, and six plans past their end were still `ACTIVE`. The spending E is
read per plan, so one expense was taken off every overlapping plan, and the
chat could act on any plan id.

**Expiry.** A plan is valid through its last day,
`start_date + duration_days - 1`, and expires when the Vietnam day
(`Asia/Ho_Chi_Minh`) is after it. The
last day still counts, matching the plan window of ADR 0009. The core
function takes `today` as an argument, so the boundary is tested without a
clock. The API sets overdue plans to `EXPIRED` before it lists open plans;
`202611280003` expires the plans that ended earlier.

**Current plan.** Among the owner's `ACTIVE` or `REBALANCED` plans that have
started and not expired, the current plan is the one with the latest
`start_date`, then the larger id. A plan that has not started is neither
current nor expired. `COLLECTING`, `READY`, `CANCELLED` and `EXPIRED` are
never current. The purchase simulation and the chat rebalance refuse any
other plan id with 409, the status the API already uses for a plan state
conflict. `GET /budget-plans/current` gives clients the same choice.

**No overlap constraint.** No exclusion constraint forbids overlapping plans.
Live data already overlaps, and the goal flow has yet to decide whether a new
plan raises the version of the old one or replaces it. Choosing one current
plan works for both: a replacement starts later and wins, and a new version
keeps its id.
