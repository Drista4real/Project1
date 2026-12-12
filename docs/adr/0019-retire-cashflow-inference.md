# Retire cashflow inference and the forecast Advisor

Accepted on 2026-12-12 for [#134](https://github.com/Drista4real/Project1/issues/134).

This decision supersedes the Model 2 and Advisor provisions of ADRs 0004
and 0008 and the balance history requirement in ADR 0009.

## Context

The Streamlit demo ran the forecaster on synthetic balances. The API had
no provider for a user's balance history and returned 503 for a valid
forecast request. Flutter reads saved records through the management API.
The Budget Engine already reads confirmed spending inside the plan window.

## Decision

Remove Model 2, including the fixed and flexible income predictors, training
artifacts, synthetic balance series, and the Gemini Advisor that interpreted
their output. Remove `POST /api/v1/forecast` without a replacement inference
endpoint. Keep the existing model identifiers for classification (1),
speech recognition (3), and receipt extraction (4).

## Consequences

Existing forecasts, alerts and consultations remain readable. Alert actions,
the database schema and stored records are unchanged. No new forecast is
generated. Chat and ingestion retain their Gemini integrations.

Purchase simulation derives the remaining budget from the plan and confirmed
expenses. It reports `INSUFFICIENT_DATA` when the balance is unknown.
Language models must never calculate balances or spending limits.
