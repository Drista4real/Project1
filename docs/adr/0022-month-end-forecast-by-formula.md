# Month-end forecast by formula

Date: 2027-01-02. Status: proposed, waiting for the team's approval.
Tickets: KZ-29 (this decision), KZ-30 (formula), KZ-31 (API).

The user wants to know what is left at the end of the month and what a day
may cost. ADR 0019 removed the previous forecast. This ADR brings a forecast
back as fixed arithmetic over recorded data.

**Why this does not contradict ADR 0019.** ADR 0019 retired a trained model
that ran on synthetic balances and a Gemini Advisor that interpreted it, and
it removed `POST /api/v1/forecast` without a replacement *inference* endpoint.
It also states that language models must never calculate balances or spending
limits. Nothing here is inferred: no trained model, no language model, no
synthetic data. That is `RULES.md`, Rule 1 (No LLM Math), which names cashflow
forecasting explicitly. The stored `cashflow_forecasts` rows stay as ADR 0019
left them: readable, never written by this feature.

**Formula.**

- Month-end balance = total balance + expected income − unpaid fixed expenses
  − average daily flexible spending × days left.
- Daily spendable = (total balance + expected income − unpaid fixed expenses
  − monthly savings target) ÷ days left.

Amounts are `Decimal`. Daily spendable is rounded down to the cent and is zero
when the numerator is negative. The savings target is not taken off the
month-end balance: it is the user's money, still in the wallets.

**Inputs.**

| Input | Source |
| --- | --- |
| Total balance | Sum of wallets with `is_included_in_total` (ADR 0005) |
| Expected income | Active recurring incomes due from today to the month's end and not received. The payroll day has no amount, so it is not used |
| Unpaid fixed expenses | Active recurring expenses of this month and not paid, overdue ones included |
| Average daily flexible spending | Expenses of the last 30 full days before today, less fixed expenses. Transfers are not expenses |
| Monthly savings target | `monthly_savings_target` of the profile; missing means zero |

Days and months are Vietnam days (`Asia/Ho_Chi_Minh`). Today is left out of
the average because it is not over. A user with a shorter history divides by
the days since their first transaction. Days without spending inside that
history count: dividing only by the days that have entries would overstate
the average of a user who does not spend every day.

**Estimate and warning.** With fewer than 14 days of data the result carries
`is_estimate`. When the month-end balance is below zero it carries
`is_negative`. Zero is not a warning.

## Decision 1: when a fixed expense is paid

Nothing records it: `next_execution_date` moves only when the user edits it,
and `fixed_expense_plan_id` needs a budget plan. It is therefore derived on
each read, by matching this month's expenses to the recurring items due in it.
An expense pays an item when either holds:

1. The amount is exactly the same, and the category is the same, or the note
   contains the item's name, or the user marked it as a fixed expense.
2. The note is exactly the item's name. The amount may differ, as for an
   electricity bill.

Case, Vietnamese marks and punctuation are ignored. One expense settles one
due date, and rule 1 runs first. The schedule repeats from
`next_execution_date` by the item's frequency. Moving that date past this
month also closes the item, so the user can always correct a missed match.

Only due dates from `start_date` on can be owed or expected, and only entries
from that day on settle them. An earlier matching expense is still that bill,
so it stays out of flexible spending.

The same match keeps rent out of flexible spending for a user without a plan.
Expenses the user marked as fixed are left out as well.

Income is matched by the same rules, and then by its category when the amount
is at least half of the expected one: a salary rarely repeats to the đồng and
the bank writes its own note. The minimum keeps a small bonus in "Lương &
Thưởng" from standing for the whole salary, and the larger item is matched
first.

An overdue expense is still owed, but at most one overdue date per item
counts, so an unrecorded daily item does not pile up. An overdue income is not
expected any more: it may already be in the balance.

The rules lean to the lower forecast, which means opposite things on each
side. For an expense a missed match only makes the forecast too low, while a
wrong one hides a bill that is still owed, so the category alone is not
enough. For income a missed match counts money twice, once in the balance and
once as expected, while a wrong one only makes the forecast too low, so the
category and half the amount are enough.

Rejected: a "paid" button or column, which needs a migration and a habit from
the user; matching an expense on category alone, where a cinema ticket would
pay for a streaming subscription; matching on amount alone.

## Decision 2: expenses under "Cần kiểm tra" count

An expense with `is_verified = false` counts as flexible spending. The money
has left the wallet; only its category is in doubt. Leaving it out would make
the average too low exactly for users whose expenses arrive from the bank. If
it turns out to be rent, the match above takes it out.

## Decision 3: the last day counts as one day

Days left = last day of the month − today + 1, so today counts. On the 17th of
a 31-day month 15 days are left, and on the last day one. The formula never
divides by zero.

## Consequences

- `GET /api/v1/month-end-forecast` returns both figures, both flags and every
  input. It writes nothing and needs no migration.
- While a budget plan is current, KZ-32 replaces the daily figure with the
  plan's allowance. This ADR does not decide that.

Known limits:

These make the forecast too high, so the team must accept them or ask for a
fix before approving:

- A late payment hides this month's bill. Rent due on 28 December and paid on
  3 January settles the 28 January date, because a payment is matched inside
  its own calendar month.
- A fixed expense declared only in a budget plan, without a recurring item,
  is in neither figure: its marker keeps it out of flexible spending, and no
  due date says it is still owed.
- An income without a category whose amount and note do not match is counted
  twice until the user picks its category or its due day ends. The SePay
  webhook gives incoming money no category, so this must be solved before
  SePay is switched on.
- An income below half of the expected amount, without a matching note, is
  counted twice in the same way.

These make it too low or only inexact:

- A bill paid on the last days of the previous month is not seen as this
  month's payment.
- An item moved past an unrecorded due date still counts that date first. Its
  next payment settles the skipped date, so the new one stays owed until the
  user moves the item again.
- Today's spending is already off the balance and today still counts as a
  full day, so the result is slightly cautious.
- An expense from a wallet excluded from the total still counts in the
  average.
- The reads are not one snapshot. A write landing between them can show in
  one figure only, until the next read.
