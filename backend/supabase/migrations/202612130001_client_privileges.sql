-- Supabase PostgreSQL 17. Keep the existing rows, ownership policies and
-- service_role grants. Scope changes to application objects only.
BEGIN;
SET LOCAL lock_timeout = '5s';

-- Retain the old connection-test table for administrators. Neither guest
-- wallets nor the notes columns on goals and loans use this table.
DROP POLICY IF EXISTS notes_public_access ON public.notes;
REVOKE ALL ON TABLE public.notes FROM PUBLIC, anon, authenticated;
REVOKE ALL ON SEQUENCE public.notes_id_seq FROM PUBLIC, anon, authenticated;

-- Guests sign in as authenticated. Only the shared category catalog has
-- a signed-out read policy. Keep that SELECT and its existing RLS filter.
REVOKE ALL ON TABLE
  public.profiles, public.accounts, public.transactions, public.tags,
  public.transaction_tags, public.budgets, public.saving_goals,
  public.debts_loans, public.recurring_transactions, public.cashflow_forecasts,
  public.cashflow_alerts, public.ai_consultations, public.ai_chat_sessions,
  public.ai_chat_messages, public.community_posts, public.community_post_likes,
  public.community_post_comments
FROM PUBLIC, anon;
REVOKE INSERT, UPDATE, DELETE, TRUNCATE, REFERENCES, TRIGGER, MAINTAIN
  ON TABLE public.categories FROM PUBLIC, anon;

-- Normal client writes still use the same policies. MAINTAIN is a separate
-- grant in PG17 and remained on budget_plan_events after ADR 0017.
REVOKE TRUNCATE, REFERENCES, TRIGGER, MAINTAIN ON TABLE
  public.profiles, public.accounts, public.categories, public.transactions,
  public.tags, public.transaction_tags, public.budgets, public.saving_goals,
  public.debts_loans, public.recurring_transactions, public.cashflow_forecasts,
  public.cashflow_alerts, public.ai_consultations, public.ai_chat_sessions,
  public.ai_chat_messages, public.community_posts, public.community_post_likes,
  public.community_post_comments, public.budget_plan_events
FROM authenticated;

REVOKE EXECUTE ON FUNCTION public.handle_updated_at(),
  public.record_wallet_initial_income(jsonb, text, bigint)
FROM PUBLIC, anon;

COMMIT;
