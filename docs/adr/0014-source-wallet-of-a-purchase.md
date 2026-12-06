# Source wallet of a purchase

Date: 2026-11-30. Status: accepted.
Release blocker (e) of `docs/large-purchase-rebalance/README.md`;
migration `202611300001_proposal_source_wallet.sql`.

The chat confirm tool sent no wallet, and `rebalance_plan` refuses a
purchase without one, so every purchase confirmed in the chat failed with
422. The only owner check on the wallet was the trigger
`guard_transaction_references`.

**An archived wallet is refused.** Archiving a wallet takes it out of use,
and the transaction API already refuses it (`TransactionService` answers 422
"Account is unavailable"). No transaction used an archived wallet when this
was decided, so the rule breaks nothing. Accepting it would let a purchase
land on a wallet the user no longer sees among their wallets in use.

**Where the wallet is checked.** Both chat tools call
`require_usable_wallet`: the wallet must be the owner's and not archived,
or the tool answers 422 "Ví không khả dụng, hãy chọn ví khác." before it
stores or writes anything. `create_budget_plan_proposal` refuses the same
wallets with 22023 and reads the wallet row `FOR SHARE`, so it cannot be
archived before the proposal commits. `rebalance_plan` is unchanged: its
trigger still checks only the owner. The confirming RPC that applies a
proposal must check the wallet again, as it rechecks everything else
(ADR 0013).

**A purchase proposal stores its wallet.** Without a wallet,
`propose_rebalance` answers the review but stores no proposal, and the
confirm tool writes nothing; both offer the wallets instead. The function
still accepts a null wallet, since direct callers such as the HTTP tests
send none, and `ON DELETE SET NULL` can clear the wallet of a stored
proposal. A proposal without a usable wallet can therefore exist, and the
confirming RPC must refuse it.

**Changing the wallet voids the earlier proposals.** A new PURCHASE proposal
with another wallet sets the earlier `ACTIVE` PURCHASE proposals of the same
plan to `CANCELLED`, or `EXPIRED` when they are past `expires_at`. It runs
under the lock on the finance revision row that the function already takes,
so the proposals of one user are written one at a time. A proposal with the
same wallet, or with none, leaves them alone, which keeps the several `ACTIVE` proposals of
retries that ADR 0013 allows. A replayed key returns its stored row and voids
nothing; the tool offers apply and cancel chips only for an `ACTIVE` row. A change of price or category with the same wallet is outside this
decision.

**The server builds the wallet chips.** The tool reads the owner's wallets
in use, oldest first, and returns them as one question, "Bạn trả bằng ví
nào?". Each chip shows the wallet's name and answers "Dùng ví <name> (mã ví
<id>)". The model never lists a wallet, and the id it sends back is checked
again. An owned id proves nothing about the user's choice, so the chat
service passes `account_id` to a budget tool only when it is the wallet the
user picked from the latest offer in the replayed history: the answer of its
chip, or its name typed by the user when no other offered wallet shares it.
The client sends tapped chips as a "Trả lời:" block of numbered lines, so
each line is read as an answer too. Two wallets with one name show their id
on the chip.
A new offer or a confirmed purchase starts a new choice, so a pick serves
one purchase. Any other id is dropped and the tool asks again; so is a pick
older than the twelve replayed messages. The
chips travel in the `questions` of the tool result:
`CHOICE_TOOLS` adds both budget tools to the question tool, for the live
turn and for the restored history, so the client renders them unchanged.
The confirm tool checks the plan first, so a refused plan never asks for a
wallet.

**Known limits.** A question has at most five chips, the client's limit. A
sixth wallet is only in the result's `wallets` list, where the model can
match a name the user types to an id the server read; there is no paging.
The confirm tool checks the wallet before calling `rebalance_plan` in a
separate read, so a wallet archived in between is still written to, with
only its owner checked by the trigger. The HTTP endpoint
`POST /budget-plans/{id}/rebalance` gains no wallet rule. Both limits are
gone: ADR 0015 confirms a stored proposal instead, and ADR 0016 removed the
endpoint and closed `rebalance_plan` to clients.

Validation on 2026-11-30: the local e2e stack (Supabase PostgreSQL 17.6)
applied every migration and ran the `sql/` checks, including
`proposal_source_wallet_test.sql`.
