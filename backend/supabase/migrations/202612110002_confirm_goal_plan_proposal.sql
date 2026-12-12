-- Apply a goal plan from a proposal the user tapped (ADR 0018).
--
-- * current_budget_plan_id is ADR 0012's current plan in SQL: an open plan
--   (ACTIVE or REBALANCED) that has started and not passed its last day, the
--   latest start_date first, then the larger id. SECURITY INVOKER and
--   internal, as claim_budget_plan_proposal: a SECURITY DEFINER function calls
--   it with the owner it already checked.
-- * confirm_goal_plan_proposal takes the proposal id, the option id, the id of
--   the user's chat message that carries the tapped chip and the key, never a
--   figure. It locks the existing goal, runs the shared claim, checks the tap
--   and the goal the user reviewed, reads R, today's allocation and spending,
--   the marked fixed expenses and the category limits of tomorrow's month,
--   recomputes the plan with goal_plan_allocation and requires it to equal
--   the tapped option. Then it creates the goal or adds X to it, inserts the
--   goal plan from tomorrow with its daily rows, writes one GOAL_APPLIED event
--   on the new plan and sets the proposal APPLIED. The old plan is not
--   written: from tomorrow the new plan is the current one.
--
-- Apply after 202612110001. Safe to run again: CREATE OR REPLACE, REVOKE and
-- GRANT only. Rollback is a new forward migration.
BEGIN;

-- ---------------------------------------------------------------------------
-- The current plan of an owner on a Vietnam day
-- ---------------------------------------------------------------------------
CREATE OR REPLACE FUNCTION public.current_budget_plan_id(p_user_id uuid, p_today date)
RETURNS bigint
LANGUAGE sql STABLE SET search_path = '' AS $$
  SELECT b.id
    FROM public.budget_plans b
   WHERE b.user_id = p_user_id
     AND b.status IN ('ACTIVE', 'REBALANCED')
     AND b.start_date <= p_today
     AND b.start_date + b.duration_days - 1 >= p_today
   ORDER BY b.start_date DESC, b.id DESC
   LIMIT 1
$$;

REVOKE ALL ON FUNCTION public.current_budget_plan_id(uuid, date)
  FROM PUBLIC, anon, authenticated;
GRANT EXECUTE ON FUNCTION public.current_budget_plan_id(uuid, date) TO service_role;

-- ---------------------------------------------------------------------------
-- Apply a goal plan proposal
-- ---------------------------------------------------------------------------
CREATE OR REPLACE FUNCTION public.confirm_goal_plan_proposal(
  p_proposal_id              uuid,
  p_option_id                text,
  p_confirmation_message_id  bigint,
  p_idempotency_key          uuid
) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path = '' AS $$
DECLARE
  c_err_input     constant text := '22023';
  -- PT409, not 40001: PostgREST retries a serialization failure (ADR 0009).
  c_err_conflict  constant text := 'PT409';
  c_zone          constant text := 'Asia/Ho_Chi_Minh';
  c_apply         constant text := 'APPLY';
  c_apply_below   constant text := 'APPLY_BELOW_FLOOR';
  c_amount        constant text := '^-?[0-9]+(\.[0-9]+)?$';
  c_goal_changed  constant text := 'Mục tiêu đã thay đổi, hãy xem lại phương án.';
  c_option_changed constant text := 'Phương án đã thay đổi, hãy xem lại.';
  v_owner        uuid := auth.uid();
  v_goal_id      bigint;
  v_fingerprint  text;
  v_claim        record;
  v_proposal     public.budget_plan_proposals%ROWTYPE;
  v_plan         public.budget_plans%ROWTYPE;
  v_goal         public.saving_goals%ROWTYPE;
  v_option       jsonb;
  v_message      record;
  v_today        date;
  v_saved        numeric;
  v_start        timestamptz;
  v_end          timestamptz;
  v_today_start  timestamptz;
  v_total        numeric;
  v_marked       numeric;
  v_today_total  numeric;
  v_today_marked numeric;
  v_remaining    numeric;
  v_food         numeric;
  v_transport    numeric;
  v_lifestyle    numeric;
  v_rows         int;
  v_month        date;
  v_needs_limit  numeric;
  v_wants_limit  numeric;
  v_review       jsonb;
  v_new_start    date;
  v_n            int;
  v_goal_before  jsonb;
  v_new_plan_id  bigint;
  v_event_id     bigint;
  v_result       jsonb;
BEGIN
  IF p_option_id IS NULL OR p_option_id NOT IN (c_apply, c_apply_below) THEN
    RAISE EXCEPTION 'Lựa chọn không áp dụng được.' USING ERRCODE = c_err_input;
  END IF;

  -- The request's content is one proposal and one option. The evidence is
  -- left out, so tapping the same chip again replays instead of conflicting.
  v_fingerprint := pg_catalog.encode(pg_catalog.sha256(pg_catalog.convert_to(
    'GOAL|' || p_proposal_id::text || '|' || p_option_id, 'UTF8')), 'hex');

  -- The existing goal is locked before the claim, so the claim's clock is
  -- read after the last wait (ADR 0015). Its id is read without a lock, as
  -- the claim reads the plan id: a stored proposal's goal id only goes NULL.
  SELECT p.goal_id INTO v_goal_id
    FROM public.budget_plan_proposals p
   WHERE p.id = p_proposal_id AND p.user_id = v_owner;
  IF v_goal_id IS NOT NULL THEN
    PERFORM 1 FROM public.saving_goals g
     WHERE g.id = v_goal_id AND g.user_id = v_owner
     FOR UPDATE;
  END IF;

  SELECT * INTO v_claim FROM public.claim_budget_plan_proposal(
    p_proposal_id, 'GOAL', p_idempotency_key, v_fingerprint);
  IF v_claim.receipt IS NOT NULL THEN
    RETURN v_claim.receipt;
  END IF;
  v_proposal := v_claim.proposal;
  v_plan := v_claim.plan;
  -- The claim checked that this is the Vietnam day of its clock.
  v_today := v_proposal.local_date;

  -- Evidence of the tap: the user's own message, written after the proposal,
  -- carries the token of the chip. The server passes its id, never the model.
  SELECT m.session_id, m.content, m.created_at INTO v_message
    FROM public.ai_chat_messages m
    JOIN public.ai_chat_sessions s ON s.id = m.session_id
   WHERE m.id = p_confirmation_message_id
     AND s.user_id = v_owner
     AND m.sender = 'user';
  IF NOT FOUND
     OR v_message.created_at < v_proposal.created_at
     OR pg_catalog.strpos(v_message.content,
          '(mã đề xuất ' || v_proposal.id::text || '/' || p_option_id || ')') = 0
     OR (v_proposal.chat_session_id IS NOT NULL
         AND v_message.session_id IS DISTINCT FROM v_proposal.chat_session_id) THEN
    RAISE EXCEPTION 'Hãy bấm lựa chọn của đề xuất để xác nhận.' USING ERRCODE = c_err_input;
  END IF;

  SELECT o INTO v_option FROM pg_catalog.jsonb_array_elements(v_proposal.options) o
   WHERE o ->> 'option_id' = p_option_id AND o ->> 'action' = c_apply
   LIMIT 1;
  IF v_option IS NULL THEN
    RAISE EXCEPTION 'Lựa chọn không thuộc đề xuất này.' USING ERRCODE = c_err_input;
  END IF;
  -- Below the floor only the chip that names the floor is consent.
  IF v_proposal.floor_acknowledgement_required IS DISTINCT FROM (p_option_id = c_apply_below) THEN
    RAISE EXCEPTION 'Cần xác nhận cảnh báo dưới sàn sống bằng đúng lựa chọn.'
      USING ERRCODE = c_err_input;
  END IF;

  -- ---- the goal the user reviewed --------------------------------------------
  IF v_proposal.goal_is_new THEN
    -- The bounds of GoalInput and saving_goals; no plan has saved for it.
    IF pg_catalog.char_length(v_proposal.goal_name) NOT BETWEEN 1 AND 500
       OR v_proposal.goal_target_amount <= 0
       OR v_proposal.goal_current_amount <> 0
       OR v_proposal.goal_target_date <= v_today
       OR v_proposal.goal_sets_target_date
       OR v_proposal.goal_saved_amount IS NOT NULL THEN
      RAISE EXCEPTION 'Mục tiêu không hợp lệ.' USING ERRCODE = c_err_input;
    END IF;
  ELSE
    -- A deleted goal cleared the proposal's goal id.
    IF v_proposal.goal_id IS NULL THEN
      RAISE EXCEPTION '%', c_goal_changed USING ERRCODE = c_err_conflict;
    END IF;
    SELECT * INTO v_goal FROM public.saving_goals g
     WHERE g.id = v_proposal.goal_id AND g.user_id = v_owner;
    -- The tap approved this goal, not only its amounts. A deadline the goal
    -- lacked is written only while it still lacks one.
    IF NOT FOUND
       OR v_goal.status <> 'in_progress'
       OR v_goal.name IS DISTINCT FROM v_proposal.goal_name
       OR v_goal.target_amount IS DISTINCT FROM v_proposal.goal_target_amount
       OR v_goal.current_amount IS DISTINCT FROM v_proposal.goal_current_amount
       OR v_goal.target_date IS DISTINCT FROM
          (CASE WHEN v_proposal.goal_sets_target_date THEN NULL
                ELSE v_proposal.goal_target_date END) THEN
      RAISE EXCEPTION '%', c_goal_changed USING ERRCODE = c_err_conflict;
    END IF;
    -- X is what the current plan set aside for this very goal.
    IF v_proposal.goal_saved_amount IS NOT NULL
       AND (v_plan.goal_id IS DISTINCT FROM v_proposal.goal_id
            OR v_plan.savings_target IS DISTINCT FROM v_proposal.goal_saved_amount) THEN
      RAISE EXCEPTION 'Khoản đã để dành không khớp kế hoạch, hãy xem lại phương án.'
        USING ERRCODE = c_err_conflict;
    END IF;
  END IF;
  v_saved := COALESCE(v_proposal.goal_saved_amount, 0);

  -- ---- the plan it replaces ---------------------------------------------------
  IF public.current_budget_plan_id(v_owner, v_today) IS DISTINCT FROM v_plan.id THEN
    RAISE EXCEPTION 'Kế hoạch không còn là kế hoạch hiện tại, hãy xem lại.'
      USING ERRCODE = c_err_conflict;
  END IF;
  -- Such a plan would beat the goal plan when its day came, or tie tomorrow.
  IF EXISTS (
    SELECT 1 FROM public.budget_plans b
     WHERE b.user_id = v_owner
       AND b.status IN ('ACTIVE', 'REBALANCED')
       AND b.start_date > v_today
  ) THEN
    RAISE EXCEPTION 'Đã có kế hoạch bắt đầu sau hôm nay.' USING ERRCODE = c_err_conflict;
  END IF;

  -- ---- R, today's spending and the marked fixed expenses ---------------------
  -- E as confirm_budget_plan_proposal reads it: the plan's window up to the
  -- claim's moment. Today's spending and M are counted inside that window.
  v_start := v_plan.start_date::timestamp AT TIME ZONE c_zone;
  v_end := GREATEST(v_start, LEAST(v_claim.checked_at,
    (v_plan.start_date + v_plan.duration_days)::timestamp AT TIME ZONE c_zone));
  v_today_start := v_today::timestamp AT TIME ZONE c_zone;
  SELECT COALESCE(SUM(t.amount), 0),
         COALESCE(SUM(t.amount) FILTER (WHERE t.fixed_expense_plan_id = v_plan.id), 0),
         COALESCE(SUM(t.amount) FILTER (WHERE t.transaction_date >= v_today_start), 0),
         COALESCE(SUM(t.amount) FILTER (WHERE t.transaction_date >= v_today_start
                                          AND t.fixed_expense_plan_id = v_plan.id), 0)
    INTO v_total, v_marked, v_today_total, v_today_marked
    FROM public.transactions t
   WHERE t.user_id = v_owner
     AND t.transaction_type = 'expense'
     AND t.transaction_date >= v_start
     AND t.transaction_date < v_end;
  v_remaining := v_plan.spendable_budget - (v_total - LEAST(v_marked, v_plan.fixed_expenses));

  -- ---- today's allocation of the plan it replaces ----------------------------
  SELECT COUNT(*),
         SUM(a.amount) FILTER (WHERE a.group_key = 'food'),
         SUM(a.amount) FILTER (WHERE a.group_key = 'transport'),
         SUM(a.amount) FILTER (WHERE a.group_key = 'lifestyle')
    INTO v_rows, v_food, v_transport, v_lifestyle
    FROM public.daily_allocations a
   WHERE a.plan_id = v_plan.id
     AND a.alloc_date = v_today
     AND a.group_key IN ('food', 'transport', 'lifestyle');
  IF v_rows <> 3 OR v_food IS NULL OR v_transport IS NULL OR v_lifestyle IS NULL THEN
    RAISE EXCEPTION 'Kế hoạch thiếu phân bổ hôm nay, hãy xem lại.' USING ERRCODE = c_err_conflict;
  END IF;

  -- ---- category limits of the month of the goal plan's first day -------------
  v_month := pg_catalog.date_trunc('month', (v_today + 1)::timestamp)::date;
  SELECT COALESCE(SUM(b.limit_amount) FILTER (WHERE c.pillar = 'needs'), 0),
         COALESCE(SUM(b.limit_amount) FILTER (WHERE c.pillar = 'wants'), 0)
    INTO v_needs_limit, v_wants_limit
    FROM public.budgets b
    JOIN public.categories c ON c.id = b.category_id
   WHERE b.user_id = v_owner
     AND b.month_year = v_month;

  -- ---- the plan the user saw must be this one ---------------------------------
  v_review := public.goal_plan_allocation(
    v_today,
    v_plan.start_date + v_plan.duration_days - 1,
    v_proposal.goal_target_date,
    v_remaining,
    v_food, v_transport, v_lifestyle,
    v_today_total - v_today_marked,
    v_plan.fixed_expenses,
    v_marked,
    v_proposal.goal_target_amount,
    v_proposal.goal_current_amount,
    v_saved,
    v_needs_limit,
    v_wants_limit);
  -- Statements run in order, so a malformed option never reaches a cast.
  IF v_option -> 'review' IS DISTINCT FROM v_review
     OR COALESCE(v_option ->> 'remaining_balance', '') !~ c_amount THEN
    RAISE EXCEPTION '%', c_option_changed USING ERRCODE = c_err_conflict;
  END IF;
  IF (v_option ->> 'remaining_balance')::numeric <> v_remaining THEN
    RAISE EXCEPTION '%', c_option_changed USING ERRCODE = c_err_conflict;
  END IF;
  -- A proposal stored around the API may hold a review no plan comes from.
  IF v_review ->> 'level' IS NULL OR v_review ->> 'level' = 'INFEASIBLE' THEN
    RAISE EXCEPTION 'Lựa chọn không áp dụng được.' USING ERRCODE = c_err_input;
  END IF;
  IF (v_review ->> 'below_floor')::boolean IS DISTINCT FROM v_proposal.floor_acknowledgement_required THEN
    RAISE EXCEPTION 'Mức sàn sống đã thay đổi, hãy xem lại phương án.' USING ERRCODE = c_err_conflict;
  END IF;
  IF (v_review ->> 'savings_target')::numeric IS DISTINCT FROM v_proposal.amount THEN
    RAISE EXCEPTION '%', c_option_changed USING ERRCODE = c_err_conflict;
  END IF;
  v_new_start := (v_review ->> 'start_date')::date;
  v_n := (v_review ->> 'duration_days')::int;

  -- ---- write -----------------------------------------------------------------
  IF v_proposal.goal_is_new THEN
    v_goal_before := NULL;
    INSERT INTO public.saving_goals (
      user_id, name, target_amount, current_amount, target_date, status
    ) VALUES (
      v_owner, v_proposal.goal_name, v_proposal.goal_target_amount, 0,
      v_proposal.goal_target_date, 'in_progress'
    ) RETURNING * INTO v_goal;
  ELSE
    v_goal_before := pg_catalog.jsonb_build_object(
      'current_amount', v_goal.current_amount, 'target_date', v_goal.target_date);
    IF v_saved > 0 OR v_proposal.goal_sets_target_date THEN
      UPDATE public.saving_goals g
         SET current_amount = g.current_amount + v_saved,
             target_date = COALESCE(g.target_date, v_proposal.goal_target_date)
       WHERE g.id = v_goal.id
      RETURNING * INTO v_goal;
    END IF;
  END IF;

  -- The confirmation's key names the plan, so a key a plan already holds is
  -- refused here rather than as a unique violation.
  INSERT INTO public.budget_plans (
    user_id, title, status, total_income, duration_days, savings_target,
    fixed_expenses, start_date, spendable_budget, daily_allowance,
    survival_floor, plan_version, config_version, idempotency_key, goal_id
  ) VALUES (
    v_owner, pg_catalog.left('Mục tiêu: ' || v_goal.name, 120), 'ACTIVE',
    (v_review ->> 'total_income')::numeric, v_n,
    (v_review ->> 'savings_target')::numeric,
    (v_review ->> 'fixed_new')::numeric, v_new_start,
    (v_review ->> 'spendable_budget')::numeric,
    (v_review ->> 'daily_allowance')::numeric,
    (v_review ->> 'survival_floor')::numeric,
    1, 'goal-plan-v1', p_idempotency_key, v_goal.id
  )
  ON CONFLICT (user_id, idempotency_key) DO NOTHING
  RETURNING id INTO v_new_plan_id;
  IF v_new_plan_id IS NULL THEN
    RAISE EXCEPTION 'Khóa xác nhận đã dùng cho yêu cầu khác.' USING ERRCODE = c_err_conflict;
  END IF;

  -- create_budget_plan's rows: the daily share, the last day the remainder.
  INSERT INTO public.daily_allocations (plan_id, day_index, alloc_date, group_key, pillar, amount)
  SELECT v_new_plan_id, d.day, v_new_start + d.day - 1, g ->> 'group_key', g ->> 'pillar',
         CASE WHEN d.day < v_n THEN (g ->> 'daily_amount')::numeric
              ELSE (g ->> 'last_day_amount')::numeric END
    FROM pg_catalog.jsonb_array_elements(v_review -> 'groups') g
    CROSS JOIN pg_catalog.generate_series(1, v_n) AS d(day);

  v_result := pg_catalog.jsonb_build_object(
    'plan_id', v_new_plan_id,
    'replaced_plan_id', v_plan.id,
    'proposal_id', v_proposal.id,
    'goal_id', v_goal.id,
    'goal_created', v_proposal.goal_is_new,
    'goal_name', v_goal.name,
    'goal_target_amount', v_goal.target_amount,
    'goal_current_amount', v_goal.current_amount,
    'goal_target_date', v_goal.target_date,
    'saved_amount', v_proposal.goal_saved_amount,
    'start_date', v_new_start,
    'duration_days', v_n,
    'level', v_review ->> 'level',
    'below_floor', (v_review ->> 'below_floor')::boolean,
    'savings_target', (v_review ->> 'savings_target')::numeric,
    'total_income', (v_review ->> 'total_income')::numeric,
    'spendable_budget', (v_review ->> 'spendable_budget')::numeric,
    'survival_floor', (v_review ->> 'survival_floor')::numeric,
    'daily_allowance_before', v_food + v_transport + v_lifestyle,
    'daily_allowance_after', (v_review ->> 'daily_allowance')::numeric,
    'groups', v_review -> 'groups'
  );
  -- On the new plan; the plan it replaces is in the before state. Proposal
  -- and accepted hold the allocation list, as every event's do (202611010003):
  -- the tapped option's, equal to the recomputed one.
  INSERT INTO public.budget_plan_events (
    plan_id, user_id, event_type, proposal, accepted,
    before_state, after_state, result, idempotency_key, request_fingerprint
  ) VALUES (
    v_new_plan_id, v_owner, 'GOAL_APPLIED', v_option -> 'review' -> 'groups', v_review -> 'groups',
    pg_catalog.jsonb_build_object(
      'plan_id', v_plan.id, 'plan_version', v_plan.plan_version,
      'remaining_balance', v_remaining, 'goal_id', v_goal.id, 'goal', v_goal_before),
    pg_catalog.jsonb_build_object(
      'plan_id', v_new_plan_id, 'goal_id', v_goal.id,
      'goal', pg_catalog.jsonb_build_object(
        'current_amount', v_goal.current_amount, 'target_date', v_goal.target_date)),
    v_result, p_idempotency_key, v_fingerprint
  ) RETURNING id INTO v_event_id;

  UPDATE public.budget_plan_proposals
     SET status = 'APPLIED', applied_event_id = v_event_id
   WHERE id = v_proposal.id;
  RETURN v_result;
END;
$$;

REVOKE ALL ON FUNCTION public.confirm_goal_plan_proposal(uuid, text, bigint, uuid)
  FROM PUBLIC, anon;
GRANT EXECUTE ON FUNCTION public.confirm_goal_plan_proposal(uuid, text, bigint, uuid)
  TO authenticated, service_role;

COMMIT;
