-- Goal plan proposals (ADR 0018): a plan names its goal, and a GOAL proposal
-- stores the goal as the user reviewed it.
--
-- * budget_plans.goal_id references saving_goals ON DELETE SET NULL, so a goal
--   stays deletable through the management API while a plan names it. Only
--   confirm_goal_plan_proposal (202612110002) writes it.
-- * budget_plan_proposals gains the reviewed goal: the existing goal's id, or
--   goal_is_new for a goal the confirmation creates; its name, target amount,
--   current amount and the deadline the plan uses; goal_sets_target_date when
--   the existing goal had no deadline and the confirmation writes the one the
--   user gave; and goal_saved_amount, the X of "đã để dành X". No CHECK ties
--   goal_id to goal_is_new: deleting a goal sets goal_id to NULL, and such a
--   CHECK would make the delete fail. The functions check it instead. GOAL
--   proposals the earlier function stored without a goal are closed, and the
--   CHECK keeps them as they are, closed and without a goal.
-- * budget_plan_events.event_type allows GOAL_APPLIED.
-- * create_budget_plan_proposal takes six goal parameters after its seventeen,
--   all DEFAULT NULL, so every PURCHASE caller keeps working. PostgreSQL cannot
--   add parameters with CREATE OR REPLACE, and two overloads would make a call
--   by name ambiguous to PostgREST, so the old signature is dropped first.
--
-- The event_type CHECK was declared inline in 202611010001, so its name is the
-- one PostgreSQL derives, budget_plan_events_event_type_check. A database whose
-- constraint has another name is handled by the DO block, which drops every
-- CHECK on event_type alone before the new one is added.
--
-- Apply before deploying the API that sends the goal parameters. Safe to run
-- again: IF NOT EXISTS, DROP ... IF EXISTS before ADD or CREATE, REVOKE and
-- GRANT only. Rollback is a new forward migration.
BEGIN;

-- ---------------------------------------------------------------------------
-- A plan names its goal
-- ---------------------------------------------------------------------------
ALTER TABLE public.budget_plans
  ADD COLUMN IF NOT EXISTS goal_id BIGINT
  REFERENCES public.saving_goals(id) ON DELETE SET NULL;

CREATE INDEX IF NOT EXISTS idx_budget_plans_goal
  ON public.budget_plans(goal_id);

-- ---------------------------------------------------------------------------
-- The goal a GOAL proposal was reviewed with
-- ---------------------------------------------------------------------------
ALTER TABLE public.budget_plan_proposals
  ADD COLUMN IF NOT EXISTS goal_id BIGINT
    REFERENCES public.saving_goals(id) ON DELETE SET NULL,
  ADD COLUMN IF NOT EXISTS goal_is_new BOOLEAN,
  ADD COLUMN IF NOT EXISTS goal_name TEXT
    CHECK (pg_catalog.char_length(goal_name) BETWEEN 1 AND 500),
  ADD COLUMN IF NOT EXISTS goal_target_amount NUMERIC(15, 2)
    CHECK (goal_target_amount > 0),
  ADD COLUMN IF NOT EXISTS goal_current_amount NUMERIC(15, 2)
    CHECK (goal_current_amount >= 0),
  ADD COLUMN IF NOT EXISTS goal_target_date DATE,
  ADD COLUMN IF NOT EXISTS goal_sets_target_date BOOLEAN,
  ADD COLUMN IF NOT EXISTS goal_saved_amount NUMERIC(15, 2)
    CHECK (goal_saved_amount > 0);

CREATE INDEX IF NOT EXISTS idx_budget_plan_proposals_goal
  ON public.budget_plan_proposals(goal_id);

-- The earlier function stored GOAL proposals without a goal. None can be
-- applied, so an open one is closed as cancel_budget_plan_proposal closes
-- it. The CHECK below keeps such a row valid only closed and without any goal
-- field, so the ON DELETE SET NULL of its wallet, category or chat session
-- still updates it, and nothing can reopen it or give it half a goal.
UPDATE public.budget_plan_proposals
   SET status = CASE WHEN expires_at <= pg_catalog.now() THEN 'EXPIRED' ELSE 'CANCELLED' END
 WHERE kind = 'GOAL' AND status = 'ACTIVE' AND goal_is_new IS NULL;

-- A purchase names no goal; a goal proposal carries every reviewed field but
-- the goal id, which a deleted goal clears, unless it is such an old one.
ALTER TABLE public.budget_plan_proposals
  DROP CONSTRAINT IF EXISTS budget_plan_proposals_goal_fields;
ALTER TABLE public.budget_plan_proposals
  ADD CONSTRAINT budget_plan_proposals_goal_fields CHECK (
    CASE kind
      WHEN 'PURCHASE' THEN
        goal_id IS NULL AND goal_is_new IS NULL AND goal_name IS NULL
        AND goal_target_amount IS NULL AND goal_current_amount IS NULL
        AND goal_target_date IS NULL AND goal_sets_target_date IS NULL
        AND goal_saved_amount IS NULL
      ELSE
        CASE WHEN goal_is_new IS NULL THEN
          status IN ('CANCELLED', 'EXPIRED')
          AND goal_id IS NULL AND goal_name IS NULL
          AND goal_target_amount IS NULL AND goal_current_amount IS NULL
          AND goal_target_date IS NULL AND goal_sets_target_date IS NULL
          AND goal_saved_amount IS NULL
        ELSE
          goal_name IS NOT NULL
          AND goal_target_amount IS NOT NULL AND goal_current_amount IS NOT NULL
          AND goal_target_date IS NOT NULL AND goal_sets_target_date IS NOT NULL
        END
    END);

-- ---------------------------------------------------------------------------
-- GOAL_APPLIED
-- ---------------------------------------------------------------------------
ALTER TABLE public.budget_plan_events
  DROP CONSTRAINT IF EXISTS budget_plan_events_event_type_check;
DO $$
DECLARE
  v_name text;
BEGIN
  -- A CHECK on event_type under a name this repository did not give it.
  FOR v_name IN
    SELECT c.conname
      FROM pg_catalog.pg_constraint c
      JOIN pg_catalog.pg_attribute a
        ON a.attrelid = c.conrelid AND a.attname = 'event_type'
     WHERE c.conrelid = 'public.budget_plan_events'::regclass
       AND c.contype = 'c'
       AND c.conkey = ARRAY[a.attnum]
  LOOP
    EXECUTE pg_catalog.format(
      'ALTER TABLE public.budget_plan_events DROP CONSTRAINT %I', v_name);
  END LOOP;
END;
$$;
ALTER TABLE public.budget_plan_events
  ADD CONSTRAINT budget_plan_events_event_type_check CHECK (event_type IN (
    'CREATED', 'REBALANCED', 'PURCHASE_CONFIRMED', 'CANCELLED', 'GOAL_APPLIED'));

-- ---------------------------------------------------------------------------
-- Create a proposal, with the goal a GOAL proposal was reviewed with
-- ---------------------------------------------------------------------------
DROP FUNCTION IF EXISTS public.create_budget_plan_proposal(
  text, bigint, int, bigint, date, numeric, jsonb, text, text, boolean, uuid,
  text, bigint, bigint, text, text, bigint);

-- The body is 202611300001's with the goal checks and columns added. The goal
-- fields are checked against the goal as it is now, read without a lock: the
-- confirmation locks the goal and compares them again (ADR 0018). Locking it
-- here, after the plan and the revision, would take the locks in the order
-- opposite to the confirmation's.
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
  p_chat_session_id                 bigint DEFAULT NULL,
  p_goal_id                         bigint DEFAULT NULL,
  p_goal_name                       text DEFAULT NULL,
  p_goal_target_amount              numeric DEFAULT NULL,
  p_goal_current_amount             numeric DEFAULT NULL,
  p_goal_target_date                date DEFAULT NULL,
  p_goal_saved_amount               numeric DEFAULT NULL
) RETURNS public.budget_plan_proposals
LANGUAGE plpgsql SECURITY DEFINER SET search_path = '' AS $$
DECLARE
  c_err_unauthenticated constant text := '42501';
  c_err_input           constant text := '22023';
  -- PT409, not 40001: PostgREST retries a serialization failure (ADR 0009).
  c_err_conflict        constant text := 'PT409';
  c_ttl                 constant interval := interval '10 minutes';
  c_zone                constant text := 'Asia/Ho_Chi_Minh';
  -- NUMERIC(15, 2): the largest amount a money column holds, plus a cent.
  c_money_limit         constant numeric := 10000000000000;
  v_owner    uuid := auth.uid();
  v_today    date := (pg_catalog.now() AT TIME ZONE c_zone)::date;
  v_plan     public.budget_plans%ROWTYPE;
  v_goal     public.saving_goals%ROWTYPE;
  v_revision bigint;
  v_row      public.budget_plan_proposals%ROWTYPE;
  v_amount   numeric;
  v_sets_date boolean;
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

    IF p_account_id IS NOT NULL THEN
      -- FOR SHARE: the wallet cannot be archived before this row commits.
      PERFORM 1 FROM public.accounts a
       WHERE a.id = p_account_id AND a.user_id = v_owner AND NOT a.is_archived
       FOR SHARE;
      IF NOT FOUND THEN
        RAISE EXCEPTION 'Ví không hợp lệ.' USING ERRCODE = c_err_input;
      END IF;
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

    IF p_kind = 'GOAL' THEN
      -- The bounds of GoalInput and the saving_goals checks; the deadline is
      -- tomorrow or later, as the goal plan starts tomorrow.
      IF p_goal_name IS NULL OR pg_catalog.char_length(p_goal_name) NOT BETWEEN 1 AND 500
         OR p_goal_target_date IS NULL OR p_goal_target_date <= v_today
         OR p_goal_target_amount IS NULL OR p_goal_target_amount <= 0
         OR p_goal_current_amount IS NULL OR p_goal_current_amount < 0
         OR p_goal_saved_amount <= 0 THEN
        RAISE EXCEPTION 'Mục tiêu không hợp lệ.' USING ERRCODE = c_err_input;
      END IF;
      FOREACH v_amount IN ARRAY ARRAY[
        p_goal_target_amount, p_goal_current_amount, COALESCE(p_goal_saved_amount, 0)
      ] LOOP
        IF v_amount >= c_money_limit OR v_amount <> pg_catalog.round(v_amount, 2) THEN
          RAISE EXCEPTION 'Số tiền không hợp lệ.' USING ERRCODE = c_err_input;
        END IF;
      END LOOP;
      IF p_goal_id IS NULL THEN
        -- A new goal starts at 0, and no plan has saved for it yet.
        IF p_goal_current_amount <> 0 OR p_goal_saved_amount IS NOT NULL THEN
          RAISE EXCEPTION 'Mục tiêu không hợp lệ.' USING ERRCODE = c_err_input;
        END IF;
        v_sets_date := false;
      ELSE
        SELECT * INTO v_goal FROM public.saving_goals g
         WHERE g.id = p_goal_id AND g.user_id = v_owner;
        IF NOT FOUND OR v_goal.status <> 'in_progress' THEN
          RAISE EXCEPTION 'Mục tiêu không hợp lệ.' USING ERRCODE = c_err_input;
        END IF;
        -- The reviewed goal is the goal as it is. A deadline the goal lacks
        -- is the user's; one it has is never replaced.
        IF v_goal.name IS DISTINCT FROM p_goal_name
           OR v_goal.target_amount IS DISTINCT FROM p_goal_target_amount
           OR v_goal.current_amount IS DISTINCT FROM p_goal_current_amount
           OR (v_goal.target_date IS NOT NULL
               AND v_goal.target_date IS DISTINCT FROM p_goal_target_date) THEN
          RAISE EXCEPTION 'Mục tiêu đã thay đổi, hãy xem lại.' USING ERRCODE = c_err_conflict;
        END IF;
        v_sets_date := v_goal.target_date IS NULL;
        -- X is what the current plan set aside for this very goal.
        IF p_goal_saved_amount IS NOT NULL
           AND (v_plan.goal_id IS DISTINCT FROM p_goal_id
                OR v_plan.savings_target IS DISTINCT FROM p_goal_saved_amount) THEN
          RAISE EXCEPTION 'Khoản đã để dành không khớp kế hoạch.' USING ERRCODE = c_err_input;
        END IF;
      END IF;
    ELSIF p_goal_id IS NOT NULL OR p_goal_name IS NOT NULL
          OR p_goal_target_amount IS NOT NULL OR p_goal_current_amount IS NOT NULL
          OR p_goal_target_date IS NOT NULL OR p_goal_saved_amount IS NOT NULL THEN
      RAISE EXCEPTION 'Đề xuất mua sắm không có mục tiêu.' USING ERRCODE = c_err_input;
    END IF;

    INSERT INTO public.budget_plan_proposals (
      user_id, plan_id, chat_session_id, kind, plan_version, source_revision,
      local_date, account_id, category_id, group_key, amount, description,
      options, digest, algorithm_version, floor_acknowledgement_required,
      expires_at, idempotency_key, request_fingerprint,
      goal_id, goal_is_new, goal_name, goal_target_amount, goal_current_amount,
      goal_target_date, goal_sets_target_date, goal_saved_amount
    ) VALUES (
      v_owner, p_plan_id, p_chat_session_id, p_kind, p_plan_version, p_source_revision,
      v_today, p_account_id, p_category_id, p_group_key, p_amount, p_description,
      p_options, p_digest, p_algorithm_version,
      COALESCE(p_floor_acknowledgement_required, false),
      -- Ten minutes, and never past the end of the Vietnam day.
      LEAST(pg_catalog.now() + c_ttl, ((v_today + 1)::timestamp AT TIME ZONE c_zone)),
      p_idempotency_key, p_request_fingerprint,
      p_goal_id,
      CASE WHEN p_kind = 'GOAL' THEN p_goal_id IS NULL END,
      p_goal_name, p_goal_target_amount, p_goal_current_amount,
      p_goal_target_date, v_sets_date, p_goal_saved_amount
    )
    ON CONFLICT ON CONSTRAINT budget_plan_proposals_idempotency_unique DO NOTHING
    RETURNING * INTO v_row;
    IF FOUND THEN
      -- Another wallet makes the earlier purchase proposals of the plan void;
      -- a proposal without a wallet chose none and voids nothing.
      IF p_kind = 'PURCHASE' AND p_account_id IS NOT NULL THEN
        UPDATE public.budget_plan_proposals p
           SET status = CASE WHEN p.expires_at <= pg_catalog.now()
                             THEN 'EXPIRED' ELSE 'CANCELLED' END
         WHERE p.user_id = v_owner
           AND p.plan_id = p_plan_id
           AND p.kind = 'PURCHASE'
           AND p.status = 'ACTIVE'
           AND p.id <> v_row.id
           AND p.account_id IS DISTINCT FROM v_row.account_id;
      END IF;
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
  text, bigint, bigint, text, text, bigint,
  bigint, text, numeric, numeric, date, numeric) FROM PUBLIC, anon;
GRANT EXECUTE ON FUNCTION public.create_budget_plan_proposal(
  text, bigint, int, bigint, date, numeric, jsonb, text, text, boolean, uuid,
  text, bigint, bigint, text, text, bigint,
  bigint, text, numeric, numeric, date, numeric) TO authenticated, service_role;

COMMIT;
