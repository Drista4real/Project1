# Bank wallet and cash wallet

Date: 2027-01-02. Status: accepted.
Ticket: KZ-9 (A3). Builds on ADR 0005 (wallet totals), ADR 0012 (current
plan), ADR 0014 (source wallet of a purchase), ADR 0022 (month-end forecast)
and ADR 0023 (SePay webhook).

## Context

The app shows one balance and its expense form never asks which wallet to
use. Every entry goes to the primary wallet, the oldest one not archived.
`set_balance` takes the wanted total and puts the whole difference on that
wallet.

SePay now reports real bank transactions and the real bank balance. With one
balance, a cash payment would change the bank figure, and stating a total
below the bank balance would push the cash wallet under zero.

## Decision

**The rule "one balance, no wallet choice" is dropped.** A user has a cash
wallet and, after linking a bank account, a bank wallet.

- The **bank wallet** is a wallet of type `bank` with an active, verified
  SePay link. The type alone is not enough, because a user can create a `bank`
  wallet by hand. Without a link it is an ordinary wallet.
- The **cash wallet** is the oldest wallet of type `cash` that is not
  archived. A user without a bank link uses the app with this wallet alone.

**The total keeps the definition of ADR 0005.** It is the sum of the wallets
with `is_included_in_total`, whatever their type. For a user with only these
two wallets, both included, it is bank plus cash. Moving money between them
does not change the total and is neither income nor spending. Plans and the
forecast use the total.

**The bank wallet follows the SePay balance.** The balance SePay sends
(`accumulated`) is the truth, and the app does not ask the user each time it
differs.

- Only the newest bank transaction sets the balance. An older one that arrives
  late is stored and does not change it.
- A missing or zero `accumulated` may mean the bank does not report it. It
  never overwrites the balance; the transaction is added or subtracted instead.
- The first balance comes from the transfer that verifies the link. That
  transfer is not spending.
- After unlinking, the history stays and the updates stop.

**Who may change what.**

| | Bank wallet | Cash wallet and other wallets |
| --- | --- | --- |
| Balance | SePay only | The user |
| Amount, wallet, type, date and deletion of a SePay transaction | Nobody | Not applicable |
| Category, note and review state of a SePay transaction | The user | Not applicable |
| Entries the user made | The user | The user |

The database enforces this, not only the API, because clients can write
through Supabase directly. Two checked database functions are the exceptions:
switching a SePay transaction between expense and wallet transfer (KZ-24), and
merging duplicates (KZ-25). Deleting the user account still removes
everything.

`set_balance` and the monthly setup take the cash amount and write only the
cash wallet. The bank balance is shown read-only.

**The transaction form has a wallet field, set to the cash wallet.** The user
can change it to any wallet in use, for an expense or an income. Typed, spoken
and scanned entries also start on the cash wallet, and their wallet can be
changed later in the same form. Without a cash wallet the default is the
oldest wallet that has no SePay link; when there is none, the user has to
choose. Nothing picks a wallet by its position in a list. A purchase confirmed
in the chat keeps asking for its wallet (ADR 0014).

**An entry the user makes on the bank wallet does not move its balance.** It
counts as spending or income, but the balance stays the one SePay sent. The
same holds when such an entry is edited, deleted or merged. Otherwise the
balance triggers would take the payment off twice, or give it back on a merge.
Only when SePay reports no usable balance is the entry added or subtracted.

**ATM withdrawals and cash deposits are wallet transfers.** A withdrawal moves
money from the bank wallet to the cash wallet, a deposit the other way. In
"Chỉ dùng ngân hàng" mode, where the cash wallet is hidden and stays at zero, a
withdrawal is an expense.

**Duplicates are suggested, not merged silently.** A user entry and a SePay
transaction with the same amount, at most 24 hours apart, are offered as one
payment. Merging keeps the SePay transaction, gives it the category and note
of the user's entry, and deletes that entry. A pair the user chose to keep
apart is not offered again.

**A gap is reported after one hour.** When the SePay balance differs from the
balance the entries give, the app waits one hour for a late webhook and then
shows "Chênh lệch chưa rõ". The gap is never counted as spending. Adding the
missing entries closes it without changing the balance.

**One daily figure.** While a budget plan is current, "mỗi ngày nên tiêu" is
the plan's daily allowance; otherwise it is the figure of ADR 0022. The
month-end balance always comes from the formula. The 14 days of data before
the "ước tính" label goes away and the 30-day average are set in ADR 0022.

## Rejected

- No wallet field on the form, with every manual entry in cash. It avoids
  entries typed on the bank wallet, but the user could not record a payment
  from another wallet.
- Asking the user to confirm each difference from SePay. SePay already has the
  real figure, and the question would come back with every missed webhook.
- Merging duplicates automatically. Two separate payments can have the same
  amount on one day, and a wrong merge deletes a real entry.

## Consequences

- D8 case UI02-01 asserts that the expense form has no wallet field. It must
  change together with the form.
- `FinanceService.set_balance`, its tests and the monthly setup change meaning
  and must be released together (KZ-13). The setup uses one number for both
  the plan's budget and the balance it sends, and needs two.
- A payment the user typed and SePay also reported counts as spending twice
  until the user merges the pair. If it was typed on the bank wallet, the bank
  balance stays right, and the pair can show as a gap meanwhile.

Left to other tickets:

- How the balance card shows wallets that are neither of the two, such as an
  e-wallet or an archived wallet still in the total (KZ-14). Its lines must
  add up to the total.
- Where a manual entry goes in "Chỉ dùng ngân hàng" mode (KZ-15).
- A cash deposit larger than the recorded cash balance (KZ-23).
