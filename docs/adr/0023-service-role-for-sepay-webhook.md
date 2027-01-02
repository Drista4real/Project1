# Use the service role key only in the SePay webhook

Date: 2027-01-02. Status: proposed in
[PR #178](https://github.com/Drista4real/Project1/pull/178).

## Context

Every other API request carries the user's access token and runs under RLS.
[ADR 0006](0006-wallet-funds-recorded-as-income.md) requires the same for wallet income.
A SePay webhook has no signed-in user: SePay only sends a bank account number
and the shared webhook key.

## Decision

The webhook alone uses `SUPABASE_SERVICE_ROLE_KEY`, on the server. It is called
only after the `Apikey` header is checked. Every query it makes names the user
found through a verified bank link. No other endpoint may use this key.

A link is verified when money leaves the bank account with the link's code in
the transfer content. An incoming transfer with the code is not accepted,
because anyone can send money to somebody else's account. Clients have no
privilege to write the code or `verified_at`.

Internal transfers are merged by `merge_sepay_transfer`, which only
`service_role` may execute.

## Consequences

A leaked key gives access to all data, so it must never reach Flutter, Git or
logs. Without both keys the webhook answers 503 and the rest of the API works.
Banks that do not report outgoing transfers cannot be linked.
