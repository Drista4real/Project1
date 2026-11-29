-- Release blocker (d) of docs/large-purchase-rebalance: the stored proposal
-- a user previews, and the finance revision a confirmation compares against.
-- ADR 0013 records the decisions.
--
-- * budget_plan_proposals holds one previewed rebalance (kind PURCHASE) or,
--   later, one goal plan (kind GOAL) with the same options shape, TTL,
--   fingerprint and cancel function.
-- * finance_revisions holds one counter per user, backfilled at 0 for every
--   existing user. Statement-level triggers on the five tables E and the
--   rebalance read raise it at least once per writing statement; it only
--   grows. A system category (user_id IS NULL) raises every user's counter.
-- * The owner only SELECTs both tables. A proposal is written by
--   create_budget_plan_proposal and cancelled by cancel_budget_plan_proposal.
--   The caller is authenticated with the user's JWT, so the stored options
--   are untrusted input: the confirming RPC must recompute them (ADR 0013).
-- * B18: anon and authenticated lose direct INSERT/UPDATE/DELETE on the two
--   new tables and on budget_plan_events. RLS alone does not stop a write
--   that the default grants allow.
--
-- Safe to run again: IF NOT EXISTS, CREATE OR REPLACE, DROP ... IF EXISTS
-- before CREATE, REVOKE and GRANT only. Rollback is a new forward migration.
BEGIN;

-- ---------------------------------------------------------------------------
-- Tables
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS public.finance_revisions (
  user_id   UUID PRIMARY KEY REFERENCES auth.users(id) ON DELETE CASCADE,
  revision  BIGINT NOT NULL DEFAULT 0 CHECK (revision >= 0)
);

-- Every existing user starts with a row, so a proposal always has a row to
-- lock. Users created later get theirs from the first write or proposal.
INSERT INTO public.finance_revisions (user_id, revision)
SELECT u.id, 0 FROM auth.users u
ON CONFLICT (user_id) DO NOTHING;

CREATE TABLE IF NOT EXISTS public.budget_plan_proposals (
  id                              UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  user_id                         UUID NOT NULL REFERENCES auth.users(id) ON DELETE CASCADE,
  -- NOT NULL for now; a GOAL proposal that creates a new plan (DAN-24) may
  -- need a forward migration that relaxes it.
  plan_id                         BIGINT NOT NULL REFERENCES public.budget_plans(id) ON DELETE CASCADE,
  chat_session_id                 BIGINT REFERENCES public.ai_chat_sessions(id) ON DELETE SET NULL,
  kind                            TEXT NOT NULL CHECK (kind IN ('PURCHASE','GOAL')),
  status                          TEXT NOT NULL DEFAULT 'ACTIVE'
                                    CHECK (status IN ('ACTIVE','CANCELLED','APPLIED','EXPIRED')),
  plan_version                    INT NOT NULL CHECK (plan_version >= 1),
  source_revision                 BIGINT NOT NULL CHECK (source_revision >= 0),
  local_date                      DATE NOT NULL,
  account_id                      BIGINT REFERENCES public.accounts(id) ON DELETE SET NULL,
  category_id                     BIGINT REFERENCES public.categories(id) ON DELETE SET NULL,
  group_key                       TEXT CHECK (group_key IN ('food','transport','lifestyle','other')),
  amount                          NUMERIC(15, 2) NOT NULL CHECK (amount > 0),
  description                     TEXT CHECK (pg_catalog.char_length(description) <= 2000),
  options                         JSONB NOT NULL CHECK (pg_catalog.jsonb_typeof(options) = 'array'),
  digest                          TEXT NOT NULL CHECK (digest ~ '^[0-9a-f]{64}$'),
  algorithm_version               TEXT NOT NULL CHECK (pg_catalog.char_length(algorithm_version) BETWEEN 1 AND 64),
  floor_acknowledgement_required  BOOLEAN NOT NULL DEFAULT false,
  expires_at                      TIMESTAMPTZ NOT NULL,
  applied_event_id                BIGINT REFERENCES public.budget_plan_events(id) ON DELETE SET NULL,
  idempotency_key                 UUID NOT NULL,
  request_fingerprint             TEXT NOT NULL CHECK (request_fingerprint ~ '^[0-9a-f]{64}$'),
  created_at                      TIMESTAMPTZ NOT NULL DEFAULT NOW(),
  -- B21: one key names one proposal of a user, whatever its kind.
  CONSTRAINT budget_plan_proposals_idempotency_unique UNIQUE (user_id, idempotency_key),
  CONSTRAINT budget_plan_proposals_expiry_after_creation CHECK (expires_at > created_at),
  CONSTRAINT budget_plan_proposals_applied_event CHECK (
    applied_event_id IS NULL OR status = 'APPLIED')
);

-- B22: every foreign key of the new table is indexed. user_id is covered by
-- (user_id, status) and by the idempotency constraint.
CREATE INDEX IF NOT EXISTS idx_budget_plan_proposals_user_status
  ON public.budget_plan_proposals(user_id, status);
CREATE INDEX IF NOT EXISTS idx_budget_plan_proposals_plan
  ON public.budget_plan_proposals(plan_id);
CREATE INDEX IF NOT EXISTS idx_budget_plan_proposals_chat_session
  ON public.budget_plan_proposals(chat_session_id);
CREATE INDEX IF NOT EXISTS idx_budget_plan_proposals_account
  ON public.budget_plan_proposals(account_id);
CREATE INDEX IF NOT EXISTS idx_budget_plan_proposals_category
  ON public.budget_plan_proposals(category_id);
CREATE INDEX IF NOT EXISTS idx_budget_plan_proposals_applied_event
  ON public.budget_plan_proposals(applied_event_id);

-- ---------------------------------------------------------------------------
-- RLS and grants (B18)
-- ---------------------------------------------------------------------------
ALTER TABLE public.finance_revisions ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.budget_plan_proposals ENABLE ROW LEVEL SECURITY;

DROP POLICY IF EXISTS "finance_revisions_select_own" ON public.finance_revisions;
CREATE POLICY "finance_revisions_select_own" ON public.finance_revisions
  FOR SELECT TO authenticated
  USING ((SELECT auth.uid()) = user_id);

DROP POLICY IF EXISTS "budget_plan_proposals_select_own" ON public.budget_plan_proposals;
CREATE POLICY "budget_plan_proposals_select_own" ON public.budget_plan_proposals
  FOR SELECT TO authenticated
  USING ((SELECT auth.uid()) = user_id);

REVOKE ALL ON TABLE public.finance_revisions, public.budget_plan_proposals
  FROM PUBLIC, anon, authenticated;
GRANT SELECT ON TABLE public.finance_revisions, public.budget_plan_proposals
  TO authenticated;
GRANT ALL ON TABLE public.finance_revisions, public.budget_plan_proposals
  TO service_role;

-- Events are written by rebalance_plan only; the API reads them.
REVOKE INSERT, UPDATE, DELETE, TRUNCATE, REFERENCES, TRIGGER
  ON TABLE public.budget_plan_events FROM PUBLIC, anon, authenticated;
REVOKE ALL ON TABLE public.budget_plan_events FROM anon;

-- ---------------------------------------------------------------------------
-- Finance revision triggers
-- ---------------------------------------------------------------------------
-- One upsert per trigger firing, from the transition tables: a bulk write of
-- daily_allocations or a batch edit of system categories does not raise a
-- counter once per row. A writing statement raises it at least once and may
-- raise it more (INSERT ... ON CONFLICT DO UPDATE fires both the INSERT and
-- the UPDATE trigger; an UPDATE that writes back the old value still
-- counts). Only users still in auth.users are counted, so a cascade from
-- deleting a user never inserts a row the FK would refuse.
CREATE OR REPLACE FUNCTION public.bump_finance_revision()
RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path = '' AS $$
DECLARE
  v_part uuid[];
  v_system boolean := false;
  v_users uuid[] := '{}';
  v_every_user boolean := false;
BEGIN
  -- old_rows and new_rows are the REFERENCING names of the triggers below.
  -- plpgsql prepares a statement only when it runs, per trigger relation,
  -- so a branch naming a transition table the trigger lacks never runs.
  IF TG_OP IN ('UPDATE', 'DELETE') THEN
    IF TG_TABLE_NAME = 'daily_allocations' THEN
      -- The owner lives on the plan. A plan already deleted by a cascade
      -- raised the counter through its own trigger.
      SELECT pg_catalog.array_agg(DISTINCT p.user_id) INTO v_part
        FROM old_rows r JOIN public.budget_plans p ON p.id = r.plan_id;
    ELSE
      -- Only categories has a NULL owner: a system category every user sees.
      SELECT pg_catalog.array_agg(DISTINCT r.user_id) FILTER (WHERE r.user_id IS NOT NULL),
             COALESCE(pg_catalog.bool_or(r.user_id IS NULL), false)
        INTO v_part, v_system
        FROM old_rows r;
    END IF;
    v_users := v_users || COALESCE(v_part, '{}');
    v_every_user := v_every_user OR v_system;
  END IF;
  IF TG_OP IN ('INSERT', 'UPDATE') THEN
    IF TG_TABLE_NAME = 'daily_allocations' THEN
      SELECT pg_catalog.array_agg(DISTINCT p.user_id) INTO v_part
        FROM new_rows r JOIN public.budget_plans p ON p.id = r.plan_id;
    ELSE
      SELECT pg_catalog.array_agg(DISTINCT r.user_id) FILTER (WHERE r.user_id IS NOT NULL),
             COALESCE(pg_catalog.bool_or(r.user_id IS NULL), false)
        INTO v_part, v_system
        FROM new_rows r;
    END IF;
    v_users := v_users || COALESCE(v_part, '{}');
    v_every_user := v_every_user OR v_system;
  END IF;

  IF v_every_user THEN
    INSERT INTO public.finance_revisions AS f (user_id, revision)
    SELECT u.id, 1 FROM auth.users u
    ON CONFLICT (user_id) DO UPDATE SET revision = f.revision + 1;
  ELSIF pg_catalog.cardinality(v_users) > 0 THEN
    INSERT INTO public.finance_revisions AS f (user_id, revision)
    SELECT u.id, 1 FROM auth.users u
     WHERE u.id = ANY (v_users)
    ON CONFLICT (user_id) DO UPDATE SET revision = f.revision + 1;
  END IF;
  RETURN NULL;
END;
$$;

-- A trigger function needs no EXECUTE grant to fire.
REVOKE ALL ON FUNCTION public.bump_finance_revision() FROM PUBLIC, anon, authenticated;
GRANT EXECUTE ON FUNCTION public.bump_finance_revision() TO service_role;

-- PostgreSQL allows a transition table only on a single-event trigger, so
-- each table gets one trigger per operation.
DO $$
DECLARE
  v_table text;
BEGIN
  FOREACH v_table IN ARRAY ARRAY[
    'transactions', 'budgets', 'categories', 'budget_plans', 'daily_allocations'
  ] LOOP
    EXECUTE pg_catalog.format('DROP TRIGGER IF EXISTS %I ON public.%I',
      'trg_' || v_table || '_revision_insert', v_table);
    EXECUTE pg_catalog.format(
      'CREATE TRIGGER %I AFTER INSERT ON public.%I '
      'REFERENCING NEW TABLE AS new_rows '
      'FOR EACH STATEMENT EXECUTE FUNCTION public.bump_finance_revision()',
      'trg_' || v_table || '_revision_insert', v_table);

    EXECUTE pg_catalog.format('DROP TRIGGER IF EXISTS %I ON public.%I',
      'trg_' || v_table || '_revision_update', v_table);
    EXECUTE pg_catalog.format(
      'CREATE TRIGGER %I AFTER UPDATE ON public.%I '
      'REFERENCING OLD TABLE AS old_rows NEW TABLE AS new_rows '
      'FOR EACH STATEMENT EXECUTE FUNCTION public.bump_finance_revision()',
      'trg_' || v_table || '_revision_update', v_table);

    EXECUTE pg_catalog.format('DROP TRIGGER IF EXISTS %I ON public.%I',
      'trg_' || v_table || '_revision_delete', v_table);
    EXECUTE pg_catalog.format(
      'CREATE TRIGGER %I AFTER DELETE ON public.%I '
      'REFERENCING OLD TABLE AS old_rows '
      'FOR EACH STATEMENT EXECUTE FUNCTION public.bump_finance_revision()',
      'trg_' || v_table || '_revision_delete', v_table);
  END LOOP;
END;
$$;

-- ---------------------------------------------------------------------------
-- Create a proposal
-- ---------------------------------------------------------------------------
-- The backend computes the options; this function binds them to what it can
-- check: the owner of the plan, wallet, category and chat session, the plan
-- version, the finance revision and the Vietnam day the options were read
-- at. The TTL, status and owner are set here, never taken from the caller.
-- The options themselves stay untrusted (ADR 0013).
CREATE OR REPLACE FUNCTION public.create_budget_plan_proposal(
  p_kind                            text,
  p_plan_id                         bigint,
  p_plan_version                    int,
  p_source_revision                 bigint,
  p_local_date                      date,
  p_amount                          numeric,
  p_options                         jsonb,
  p_digest                          text,
  p_algorithm_version               text,
  p_floor_acknowledgement_required  boolean,
  p_idempotency_key                 uuid,
  p_request_fingerprint             text,
  p_account_id                      bigint DEFAULT NULL,
  p_category_id                     bigint DEFAULT NULL,
  p_group_key                       text DEFAULT NULL,
  p_description                     text DEFAULT NULL,
  p_chat_session_id                 bigint DEFAULT NULL
) RETURNS public.budget_plan_proposals
LANGUAGE plpgsql SECURITY DEFINER SET search_path = '' AS $$
DECLARE
  c_err_unauthenticated constant text := '42501';
  c_err_input           constant text := '22023';
  -- PT409, not 40001: PostgREST retries a serialization failure (ADR 0009).
  c_err_conflict        constant text := 'PT409';
  c_ttl                 constant interval := interval '10 minutes';
  c_zone                constant text := 'Asia/Ho_Chi_Minh';
  v_owner    uuid := auth.uid();
  v_today    date := (pg_catalog.now() AT TIME ZONE c_zone)::date;
  v_plan     public.budget_plans%ROWTYPE;
  v_revision bigint;
  v_row      public.budget_plan_proposals%ROWTYPE;
BEGIN
  IF v_owner IS NULL THEN
    RAISE EXCEPTION 'Authentication required' USING ERRCODE = c_err_unauthenticated;
  END IF;
  IF p_idempotency_key IS NULL OR p_request_fingerprint IS NULL THEN
    RAISE EXCEPTION 'Thiếu idempotency key.' USING ERRCODE = c_err_input;
  END IF;

  SELECT * INTO v_row FROM public.budget_plan_proposals
   WHERE user_id = v_owner AND idempotency_key = p_idempotency_key;
  IF NOT FOUND THEN
    SELECT * INTO v_plan FROM public.budget_plans
     WHERE id = p_plan_id AND user_id = v_owner
     FOR SHARE;
    IF NOT FOUND THEN
      RAISE EXCEPTION 'Kế hoạch không khả dụng.' USING ERRCODE = c_err_unauthenticated;
    END IF;
    IF v_plan.status NOT IN ('ACTIVE', 'REBALANCED') THEN
      RAISE EXCEPTION 'Kế hoạch không còn hiệu lực.' USING ERRCODE = c_err_conflict;
    END IF;
    IF v_plan.plan_version IS DISTINCT FROM p_plan_version THEN
      RAISE EXCEPTION 'Kế hoạch đã thay đổi, hãy tải lại.' USING ERRCODE = c_err_conflict;
    END IF;

    -- The revision row must exist to be locked: a user without one gets it
    -- at 0 first. A write committed before this lock raised the revision
    -- and is a conflict. A writer reaching its trigger after the lock waits
    -- for this commit; the proposal is then stored and goes stale when the
    -- writer commits, so the confirmation must refuse it by revision.
    INSERT INTO public.finance_revisions (user_id, revision)
    VALUES (v_owner, 0)
    ON CONFLICT (user_id) DO NOTHING;
    SELECT revision INTO v_revision FROM public.finance_revisions
     WHERE user_id = v_owner
     FOR UPDATE;
    IF v_revision IS DISTINCT FROM p_source_revision THEN
      RAISE EXCEPTION 'Dữ liệu tài chính đã thay đổi, hãy xem lại đề xuất.'
        USING ERRCODE = c_err_conflict;
    END IF;
    IF p_local_date IS DISTINCT FROM v_today THEN
      RAISE EXCEPTION 'Đã sang ngày mới, hãy xem lại đề xuất.' USING ERRCODE = c_err_conflict;
    END IF;

    IF p_account_id IS NOT NULL AND NOT EXISTS (
      SELECT 1 FROM public.accounts a
       WHERE a.id = p_account_id AND a.user_id = v_owner
    ) THEN
      RAISE EXCEPTION 'Ví không hợp lệ.' USING ERRCODE = c_err_input;
    END IF;
    IF p_category_id IS NOT NULL AND NOT EXISTS (
      SELECT 1 FROM public.categories c
       WHERE c.id = p_category_id
         AND (c.user_id IS NULL OR c.user_id = v_owner)
         AND NOT c.is_income
    ) THEN
      RAISE EXCEPTION 'Danh mục không hợp lệ.' USING ERRCODE = c_err_input;
    END IF;
    IF p_chat_session_id IS NOT NULL AND NOT EXISTS (
      SELECT 1 FROM public.ai_chat_sessions s
       WHERE s.id = p_chat_session_id AND s.user_id = v_owner
    ) THEN
      RAISE EXCEPTION 'Phiên trò chuyện không hợp lệ.' USING ERRCODE = c_err_input;
    END IF;

    INSERT INTO public.budget_plan_proposals (
      user_id, plan_id, chat_session_id, kind, plan_version, source_revision,
      local_date, account_id, category_id, group_key, amount, description,
      options, digest, algorithm_version, floor_acknowledgement_required,
      expires_at, idempotency_key, request_fingerprint
    ) VALUES (
      v_owner, p_plan_id, p_chat_session_id, p_kind, p_plan_version, p_source_revision,
      v_today, p_account_id, p_category_id, p_group_key, p_amount, p_description,
      p_options, p_digest, p_algorithm_version,
      COALESCE(p_floor_acknowledgement_required, false),
      -- Ten minutes, and never past the end of the Vietnam day.
      LEAST(pg_catalog.now() + c_ttl, ((v_today + 1)::timestamp AT TIME ZONE c_zone)),
      p_idempotency_key, p_request_fingerprint
    )
    ON CONFLICT ON CONSTRAINT budget_plan_proposals_idempotency_unique DO NOTHING
    RETURNING * INTO v_row;
    IF FOUND THEN
      RETURN v_row;
    END IF;
    -- A concurrent call with the same key stored its row first.
    SELECT * INTO v_row FROM public.budget_plan_proposals
     WHERE user_id = v_owner AND idempotency_key = p_idempotency_key;
  END IF;

  -- A repeated key answers for the same request only, and never hands back
  -- an ACTIVE proposal past its expiry as if it were still valid.
  IF v_row.request_fingerprint IS DISTINCT FROM p_request_fingerprint THEN
    RAISE EXCEPTION 'Khóa đề xuất đã dùng cho yêu cầu khác.' USING ERRCODE = c_err_conflict;
  END IF;
  IF v_row.status = 'ACTIVE' AND v_row.expires_at <= pg_catalog.now() THEN
    RAISE EXCEPTION 'Đề xuất đã hết hạn, hãy xem lại.' USING ERRCODE = c_err_conflict;
  END IF;
  RETURN v_row;
END;
$$;

REVOKE ALL ON FUNCTION public.create_budget_plan_proposal(
  text, bigint, int, bigint, date, numeric, jsonb, text, text, boolean, uuid,
  text, bigint, bigint, text, text, bigint) FROM PUBLIC, anon;
GRANT EXECUTE ON FUNCTION public.create_budget_plan_proposal(
  text, bigint, int, bigint, date, numeric, jsonb, text, text, boolean, uuid,
  text, bigint, bigint, text, text, bigint) TO authenticated, service_role;

-- ---------------------------------------------------------------------------
-- Cancel a proposal
-- ---------------------------------------------------------------------------
-- Postponing or cancelling writes no finance data: only the status moves.
-- Cancelling twice returns the cancelled proposal. An ACTIVE proposal past
-- its expiry becomes EXPIRED instead, and an expired one is returned as it
-- is: either way it cannot be applied. Only an applied proposal is refused.
CREATE OR REPLACE FUNCTION public.cancel_budget_plan_proposal(p_proposal_id uuid)
RETURNS public.budget_plan_proposals
LANGUAGE plpgsql SECURITY DEFINER SET search_path = '' AS $$
DECLARE
  c_err_unauthenticated constant text := '42501';
  c_err_conflict        constant text := 'PT409';
  c_status_active       constant text := 'ACTIVE';
  c_status_cancelled    constant text := 'CANCELLED';
  c_status_expired      constant text := 'EXPIRED';
  v_owner uuid := auth.uid();
  v_row   public.budget_plan_proposals%ROWTYPE;
BEGIN
  IF v_owner IS NULL THEN
    RAISE EXCEPTION 'Authentication required' USING ERRCODE = c_err_unauthenticated;
  END IF;
  SELECT * INTO v_row FROM public.budget_plan_proposals
   WHERE id = p_proposal_id AND user_id = v_owner
   FOR UPDATE;
  IF NOT FOUND THEN
    RAISE EXCEPTION 'Đề xuất không khả dụng.' USING ERRCODE = c_err_unauthenticated;
  END IF;
  IF v_row.status IN (c_status_cancelled, c_status_expired) THEN
    RETURN v_row;
  END IF;
  IF v_row.status <> c_status_active THEN
    RAISE EXCEPTION 'Đề xuất đã được áp dụng.' USING ERRCODE = c_err_conflict;
  END IF;
  UPDATE public.budget_plan_proposals
     SET status = CASE WHEN expires_at <= pg_catalog.now()
                       THEN c_status_expired ELSE c_status_cancelled END
   WHERE id = p_proposal_id
  RETURNING * INTO v_row;
  RETURN v_row;
END;
$$;

REVOKE ALL ON FUNCTION public.cancel_budget_plan_proposal(uuid) FROM PUBLIC, anon;
GRANT EXECUTE ON FUNCTION public.cancel_budget_plan_proposal(uuid)
  TO authenticated, service_role;

COMMIT;
