-- Goal plan proposals and their confirmation (202612110001, 202612110002).
-- Runs as the migrating superuser after every migration, in a transaction that
-- is rolled back, so the HTTP tests that follow start from the same database.
-- goal_plan_races_test.sql covers the locks under real concurrency.
--
-- The example: day 5 of a 30-day plan, so its last day is today + 25 and a
-- goal plan runs 25 days from tomorrow. Spendable 3,000,000, fixed 3,000,000,
-- groups food 60,000 / transport 15,000 / lifestyle 25,000 a day. In the
-- window: 400,000 on day 2, a fixed 2,000,000 marked on day 1, and today
-- 30,000 plus a fixed 100,000 marked; a fixed 500,000 marked before the window
-- counts nowhere. So M = 2,100,000, E = 2,530,000 - 2,100,000 = 430,000,
-- R = 2,570,000, today's spending 30,000, carry = 2,570,000 - 70,000 =
-- 2,500,000 and fixed_new = 900,000.
BEGIN;

CREATE FUNCTION pg_temp.check(p_ok boolean, p_label text) RETURNS void LANGUAGE plpgsql AS $$
BEGIN
  IF p_ok IS NOT TRUE THEN
    RAISE EXCEPTION 'Goal plan check failed: %', p_label;
  END IF;
END;
$$;

CREATE FUNCTION pg_temp.today() RETURNS date LANGUAGE sql AS $$
  SELECT (now() AT TIME ZONE 'Asia/Ho_Chi_Minh')::date
$$;

CREATE FUNCTION pg_temp.as_user(p_user uuid) RETURNS void LANGUAGE plpgsql AS $$
BEGIN
  PERFORM set_config('request.jwt.claims',
    json_build_object('sub', p_user, 'role', 'authenticated')::text, true);
END;
$$;

CREATE FUNCTION pg_temp.wallet(p_user uuid) RETURNS bigint LANGUAGE sql AS $$
  SELECT id FROM public.accounts WHERE user_id = p_user ORDER BY id LIMIT 1
$$;

-- The example's user and plan; returns the plan id.
CREATE FUNCTION pg_temp.setup(p_user uuid) RETURNS bigint LANGUAGE plpgsql AS $$
DECLARE
  v_plan bigint;
  v_start date := pg_temp.today() - 4;
  v_day1 timestamptz := (pg_temp.today() - 4)::timestamp AT TIME ZONE 'Asia/Ho_Chi_Minh';
BEGIN
  INSERT INTO auth.users (id, email, aud, role)
  VALUES (p_user, p_user::text || '@example.com', 'authenticated', 'authenticated');
  INSERT INTO public.budget_plans (
    user_id, status, total_income, duration_days, fixed_expenses, savings_target,
    start_date, spendable_budget, daily_allowance, survival_floor)
  VALUES (p_user, 'ACTIVE', 8000000, 30, 3000000, 2000000, v_start, 3000000, 100000, 10000)
  RETURNING id INTO v_plan;
  INSERT INTO public.daily_allocations (plan_id, day_index, alloc_date, group_key, pillar, amount)
  SELECT v_plan, d, v_start + d - 1, g.key, g.pillar, g.amount
    FROM generate_series(1, 30) d,
         (VALUES ('food', 'needs', 60000), ('transport', 'needs', 15000),
                 ('lifestyle', 'wants', 25000)) AS g(key, pillar, amount);
  INSERT INTO public.transactions (
    user_id, account_id, amount, transaction_type, transaction_date, fixed_expense_plan_id)
  VALUES (p_user, pg_temp.wallet(p_user), 400000, 'expense', v_day1 + interval '1 day 12 hours', NULL),
         (p_user, pg_temp.wallet(p_user), 2000000, 'expense', v_day1 + interval '12 hours', v_plan),
         (p_user, pg_temp.wallet(p_user), 500000, 'expense', v_day1 - interval '2 days', v_plan),
         (p_user, pg_temp.wallet(p_user), 30000, 'expense', now(), NULL),
         (p_user, pg_temp.wallet(p_user), 100000, 'expense', now(), v_plan);
  RETURN v_plan;
END;
$$;

-- The engine's review of a goal on the example's figures: what the backend
-- would show and store, read independently of the confirmation.
CREATE FUNCTION pg_temp.review(
  p_target numeric, p_current numeric, p_saved numeric, p_date date,
  p_needs numeric DEFAULT 0, p_wants numeric DEFAULT 0
) RETURNS jsonb LANGUAGE sql AS $$
  SELECT public.goal_plan_allocation(
    pg_temp.today(), pg_temp.today() + 25, p_date, 2570000, 60000, 15000, 25000, 30000,
    3000000, 2100000, p_target, p_current, p_saved, p_needs, p_wants)
$$;

CREATE FUNCTION pg_temp.options(
  p_review jsonb, p_option text DEFAULT 'APPLY', p_remaining text DEFAULT '2570000.00'
) RETURNS jsonb LANGUAGE sql AS $$
  SELECT jsonb_build_array(
    jsonb_build_object('option_id', p_option, 'action', 'APPLY', 'label', 'Áp dụng',
      'review', p_review, 'remaining_balance', p_remaining),
    jsonb_build_object('option_id', 'CANCEL', 'action', 'CANCEL', 'label', 'Để sau'))
$$;

-- Stores a goal proposal as the user through create_budget_plan_proposal.
-- Without overrides it stores what the backend would: the review of the
-- given goal, its savings target as the amount and its floor flag.
CREATE FUNCTION pg_temp.propose_goal(
  p_user uuid, p_plan bigint, p_goal bigint, p_name text, p_target numeric,
  p_current numeric, p_date date, p_saved numeric DEFAULT NULL,
  p_options jsonb DEFAULT NULL, p_amount numeric DEFAULT NULL,
  p_below boolean DEFAULT NULL, p_kind text DEFAULT 'GOAL',
  p_needs numeric DEFAULT 0, p_wants numeric DEFAULT 0
) RETURNS uuid LANGUAGE plpgsql AS $$
DECLARE
  v_review jsonb := pg_temp.review(p_target, p_current, COALESCE(p_saved, 0), p_date, p_needs, p_wants);
  v_below boolean := COALESCE(p_below, (v_review ->> 'below_floor')::boolean, false);
  v_version int := (SELECT plan_version FROM public.budget_plans WHERE id = p_plan);
  v_revision bigint := (SELECT revision FROM public.finance_revisions WHERE user_id = p_user);
  v_row public.budget_plan_proposals;
BEGIN
  PERFORM pg_temp.as_user(p_user);
  SET LOCAL ROLE authenticated;
  SELECT * INTO v_row FROM public.create_budget_plan_proposal(
    p_kind => p_kind, p_plan_id => p_plan, p_plan_version => v_version,
    p_source_revision => COALESCE(v_revision, 0), p_local_date => pg_temp.today(),
    p_amount => COALESCE(p_amount, (v_review ->> 'savings_target')::numeric, 1),
    p_options => COALESCE(p_options, pg_temp.options(v_review,
      CASE WHEN v_below THEN 'APPLY_BELOW_FLOOR' ELSE 'APPLY' END)),
    p_digest => repeat('a', 64), p_algorithm_version => 'goal-plan-v1',
    p_floor_acknowledgement_required => v_below,
    p_idempotency_key => gen_random_uuid(), p_request_fingerprint => repeat('f', 64),
    p_goal_id => p_goal, p_goal_name => p_name, p_goal_target_amount => p_target,
    p_goal_current_amount => p_current, p_goal_target_date => p_date,
    p_goal_saved_amount => p_saved);
  RESET ROLE;
  RETURN v_row.id;
END;
$$;

-- The proposal as stored, read after the statement that stored it.
CREATE FUNCTION pg_temp.stored(p_id uuid) RETURNS public.budget_plan_proposals
LANGUAGE sql AS $$
  SELECT * FROM public.budget_plan_proposals WHERE id = p_id
$$;

-- The SQLSTATE and message of the same call, or OK; a refusal stores nothing.
CREATE FUNCTION pg_temp.propose_reason(
  p_user uuid, p_plan bigint, p_goal bigint, p_name text, p_target numeric,
  p_current numeric, p_date date, p_saved numeric DEFAULT NULL,
  p_kind text DEFAULT 'GOAL'
) RETURNS text LANGUAGE plpgsql AS $$
BEGIN
  PERFORM pg_temp.propose_goal(p_user, p_plan, p_goal, p_name, p_target, p_current,
    p_date, p_saved, p_kind => p_kind);
  RETURN 'OK';
EXCEPTION WHEN OTHERS THEN
  RETURN SQLSTATE || ' ' || SQLERRM;
END;
$$;

-- A goal proposal written straight to the table, every field as given: what
-- a defect of the backend, or a forged option, would leave there.
CREATE FUNCTION pg_temp.forge(
  p_user uuid, p_plan bigint, p_goal bigint, p_is_new boolean, p_name text,
  p_target numeric, p_current numeric, p_date date, p_sets boolean, p_saved numeric,
  p_options jsonb, p_amount numeric, p_below boolean DEFAULT false
) RETURNS uuid LANGUAGE sql AS $$
  INSERT INTO public.budget_plan_proposals (
    user_id, plan_id, kind, plan_version, source_revision, local_date, amount,
    options, digest, algorithm_version, floor_acknowledgement_required, expires_at,
    idempotency_key, request_fingerprint, goal_id, goal_is_new, goal_name,
    goal_target_amount, goal_current_amount, goal_target_date, goal_sets_target_date,
    goal_saved_amount)
  SELECT p_user, p_plan, 'GOAL', b.plan_version,
         (SELECT revision FROM public.finance_revisions WHERE user_id = p_user),
         pg_temp.today(), p_amount, p_options, repeat('a', 64), 'goal-plan-v1', p_below,
         now() + interval '10 minutes', gen_random_uuid(), repeat('e', 64),
         p_goal, p_is_new, p_name, p_target, p_current, p_date, p_sets, p_saved
    FROM public.budget_plans b WHERE b.id = p_plan
  RETURNING id
$$;

-- After a tracked write made for a test, the proposal reads the revision it
-- left, so the claim lets the call reach the check under test.
CREATE FUNCTION pg_temp.restamp(p_proposal uuid) RETURNS void LANGUAGE sql AS $$
  UPDATE public.budget_plan_proposals p
     SET source_revision = (SELECT revision FROM public.finance_revisions f
                             WHERE f.user_id = p.user_id)
   WHERE p.id = p_proposal
$$;

-- A chat message of the user's session.
CREATE FUNCTION pg_temp.message(p_user uuid, p_text text, p_sender text DEFAULT 'user')
RETURNS bigint LANGUAGE plpgsql AS $$
DECLARE
  v_session bigint;
  v_id bigint;
BEGIN
  PERFORM pg_temp.as_user(p_user);
  SELECT id INTO v_session FROM public.ai_chat_sessions WHERE user_id = p_user LIMIT 1;
  IF v_session IS NULL THEN
    INSERT INTO public.ai_chat_sessions (user_id) VALUES (p_user) RETURNING id INTO v_session;
  END IF;
  INSERT INTO public.ai_chat_messages (session_id, sender, content)
  VALUES (v_session, p_sender, p_text) RETURNING id INTO v_id;
  RETURN v_id;
END;
$$;

-- The message the client sends when the user taps a proposal chip.
CREATE FUNCTION pg_temp.tap(p_user uuid, p_proposal uuid, p_option text) RETURNS bigint
LANGUAGE sql AS $$
  SELECT pg_temp.message(p_user,
    'Trả lời:' || chr(10) || '1. Áp dụng (mã đề xuất ' || p_proposal || '/' || p_option || ')')
$$;

CREATE FUNCTION pg_temp.confirm(
  p_user uuid, p_proposal uuid, p_option text, p_message bigint, p_key uuid
) RETURNS jsonb LANGUAGE plpgsql AS $$
DECLARE
  v_result jsonb;
BEGIN
  PERFORM pg_temp.as_user(p_user);
  SET LOCAL ROLE authenticated;
  v_result := public.confirm_goal_plan_proposal(p_proposal, p_option, p_message, p_key);
  RESET ROLE;
  RETURN v_result;
END;
$$;

-- The SQLSTATE and message of a confirmation, or OK; a refusal writes nothing.
CREATE FUNCTION pg_temp.confirm_reason(
  p_user uuid, p_proposal uuid, p_option text, p_message bigint, p_key uuid
) RETURNS text LANGUAGE plpgsql AS $$
BEGIN
  PERFORM pg_temp.confirm(p_user, p_proposal, p_option, p_message, p_key);
  RETURN 'OK';
EXCEPTION WHEN OTHERS THEN
  RETURN SQLSTATE || ' ' || SQLERRM;
END;
$$;

-- The tapped chip confirmed under a fresh key: the SQLSTATE and message, or OK.
CREATE FUNCTION pg_temp.reason(p_user uuid, p_proposal uuid, p_option text DEFAULT 'APPLY')
RETURNS text LANGUAGE sql AS $$
  SELECT pg_temp.confirm_reason(p_user, p_proposal, p_option,
    pg_temp.tap(p_user, p_proposal, p_option), gen_random_uuid())
$$;

CREATE FUNCTION pg_temp.apply(p_user uuid, p_proposal uuid, p_option text DEFAULT 'APPLY')
RETURNS jsonb LANGUAGE sql AS $$
  SELECT pg_temp.confirm(p_user, p_proposal, p_option,
    pg_temp.tap(p_user, p_proposal, p_option), gen_random_uuid())
$$;

-- Deletes a goal as its owner through the authenticated role; OK or SQLSTATE.
CREATE FUNCTION pg_temp.delete_goal(p_user uuid, p_goal bigint) RETURNS text
LANGUAGE plpgsql AS $$
BEGIN
  PERFORM pg_temp.as_user(p_user);
  SET LOCAL ROLE authenticated;
  DELETE FROM public.saving_goals WHERE id = p_goal;
  RESET ROLE;
  RETURN 'OK';
EXCEPTION WHEN OTHERS THEN
  RETURN SQLSTATE || ' ' || SQLERRM;
END;
$$;

-- An ordinary plan the user creates under a key, through create_budget_plan.
CREATE FUNCTION pg_temp.create_plan(p_user uuid, p_start date, p_key uuid) RETURNS bigint
LANGUAGE plpgsql AS $$
DECLARE
  v_plan public.budget_plans;
BEGIN
  PERFORM pg_temp.as_user(p_user);
  SET LOCAL ROLE authenticated;
  v_plan := public.create_budget_plan('Cũ', 1000000, 10, 0, 0, NULL, 50, 20, 30, p_start, p_key);
  RESET ROLE;
  RETURN v_plan.id;
END;
$$;

-- Runs a statement as the superuser; OK or its SQLSTATE.
CREATE FUNCTION pg_temp.sqlstate(p_sql text) RETURNS text LANGUAGE plpgsql AS $$
BEGIN
  EXECUTE p_sql;
  RETURN 'OK';
EXCEPTION WHEN OTHERS THEN
  RETURN SQLSTATE;
END;
$$;

-- Everything a confirmation could write for the user, as one comparable value.
CREATE FUNCTION pg_temp.snapshot(p_user uuid) RETURNS text LANGUAGE sql AS $$
  SELECT concat_ws(' | ',
    (SELECT string_agg(concat_ws(',', id, status, plan_version, goal_id), ';' ORDER BY id)
       FROM public.budget_plans WHERE user_id = p_user),
    (SELECT count(*) FROM public.daily_allocations a
       JOIN public.budget_plans p ON p.id = a.plan_id WHERE p.user_id = p_user),
    (SELECT string_agg(concat_ws(',', id, name, current_amount, target_date, status), ';' ORDER BY id)
       FROM public.saving_goals WHERE user_id = p_user),
    (SELECT count(*) FROM public.budget_plan_events WHERE user_id = p_user),
    (SELECT string_agg(concat_ws(',', id, status), ';' ORDER BY id)
       FROM public.budget_plan_proposals WHERE user_id = p_user))
$$;

-- ---------------------------------------------------------------------------
-- Catalog: grants, function kinds and the goal columns
-- ---------------------------------------------------------------------------
DO $$
DECLARE
  c_confirm constant regprocedure := 'public.confirm_goal_plan_proposal(uuid, text, bigint, uuid)';
  c_current constant regprocedure := 'public.current_budget_plan_id(uuid, date)';
  c_engine constant regprocedure := 'public.goal_plan_allocation(date, date, date, numeric, '
    'numeric, numeric, numeric, numeric, numeric, numeric, numeric, numeric, numeric, numeric, numeric)';
BEGIN
  PERFORM pg_temp.check(
    has_function_privilege('authenticated', c_confirm, 'EXECUTE')
    AND has_function_privilege('service_role', c_confirm, 'EXECUTE')
    AND NOT has_function_privilege('anon', c_confirm, 'EXECUTE'),
    'a signed-in user may confirm, anon may not');
  PERFORM pg_temp.check(
    NOT has_function_privilege('authenticated', c_current, 'EXECUTE')
    AND NOT has_function_privilege('anon', c_current, 'EXECUTE')
    AND has_function_privilege('service_role', c_current, 'EXECUTE')
    AND NOT has_function_privilege('authenticated', c_engine, 'EXECUTE')
    AND NOT has_function_privilege('anon', c_engine, 'EXECUTE'),
    'the current plan helper and the engine are internal');
  PERFORM pg_temp.check(
    EXISTS (SELECT 1 FROM pg_proc WHERE oid = c_confirm
             AND prosecdef AND 'search_path=""' = ANY (proconfig))
    AND EXISTS (SELECT 1 FROM pg_proc WHERE oid = c_current
                 AND NOT prosecdef AND 'search_path=""' = ANY (proconfig)),
    'the RPC is SECURITY DEFINER, the helper SECURITY INVOKER, both with an empty search_path');

  PERFORM pg_temp.check(
    (SELECT count(*) FROM pg_constraint
      WHERE contype = 'f' AND confrelid = 'public.saving_goals'::regclass
        AND confdeltype = 'n'
        AND conrelid IN ('public.budget_plans'::regclass,
                         'public.budget_plan_proposals'::regclass)) = 2,
    'a plan and a proposal name their goal ON DELETE SET NULL');
  PERFORM pg_temp.check(
    EXISTS (SELECT 1 FROM pg_index i
             WHERE i.indrelid = 'public.budget_plans'::regclass
               AND i.indkey[0] = (SELECT attnum FROM pg_attribute
                                   WHERE attrelid = i.indrelid AND attname = 'goal_id')),
    'budget_plans.goal_id is indexed');
  PERFORM pg_temp.check(
    NOT EXISTS (SELECT 1 FROM pg_constraint
                 WHERE conrelid = 'public.budget_plan_proposals'::regclass
                   AND contype = 'c'
                   AND pg_get_constraintdef(oid) ~ 'goal_id IS NOT NULL'),
    'no CHECK forces a goal id, so a goal stays deletable');
  PERFORM pg_temp.check(
    (SELECT count(*) FROM pg_constraint c
       JOIN pg_attribute a ON a.attrelid = c.conrelid AND a.attname = 'event_type'
      WHERE c.conrelid = 'public.budget_plan_events'::regclass
        AND c.contype = 'c' AND c.conkey = ARRAY[a.attnum]) = 1
    AND pg_get_constraintdef((SELECT oid FROM pg_constraint
                               WHERE conrelid = 'public.budget_plan_events'::regclass
                                 AND conname = 'budget_plan_events_event_type_check'))
        ~ 'GOAL_APPLIED',
    'one CHECK on event_type, and it allows GOAL_APPLIED');
  PERFORM pg_temp.check(
    NOT has_table_privilege('authenticated', 'public.budget_plans', 'UPDATE')
    AND NOT has_table_privilege('authenticated', 'public.budget_plan_proposals', 'UPDATE')
    AND has_table_privilege('authenticated', 'public.budget_plans', 'SELECT'),
    'a client only reads plans and proposals');
  RAISE NOTICE 'Goal plan catalog checks passed';
END;
$$;

-- ---------------------------------------------------------------------------
-- Storing a goal proposal (202612110001)
-- ---------------------------------------------------------------------------
DO $$
DECLARE
  u constant uuid := gen_random_uuid();
  o constant uuid := gen_random_uuid();
  d constant date := pg_temp.today() + 100;
  v_plan bigint;
  v_goal bigint;
  v_undated bigint;
  v_done bigint;
  v_foreign bigint;
  v_row public.budget_plan_proposals;
BEGIN
  v_plan := pg_temp.setup(u);
  PERFORM pg_temp.setup(o);
  INSERT INTO public.saving_goals (user_id, name, target_amount, current_amount, target_date)
  VALUES (u, 'Đà Lạt', 6000000, 1000000, d) RETURNING id INTO v_goal;
  INSERT INTO public.saving_goals (user_id, name, target_amount, current_amount, target_date)
  VALUES (u, 'Laptop', 4000000, 0, NULL) RETURNING id INTO v_undated;
  INSERT INTO public.saving_goals (user_id, name, target_amount, current_amount, target_date, status)
  VALUES (u, 'Xong', 1000000, 0, d, 'completed') RETURNING id INTO v_done;
  INSERT INTO public.saving_goals (user_id, name, target_amount, current_amount, target_date)
  VALUES (o, 'Của người khác', 1000000, 0, d) RETURNING id INTO v_foreign;

  -- Input the function refuses, 22023.
  PERFORM pg_temp.check(pg_temp.propose_reason(u, v_plan, NULL, 'Đà Lạt', 1000000, 0, d,
      p_kind => 'PURCHASE') LIKE '22023 %', 'a purchase names no goal');
  PERFORM pg_temp.check(pg_temp.propose_reason(u, v_plan, NULL, NULL, 1000000, 0, d)
      LIKE '22023 %', 'a goal has a name');
  PERFORM pg_temp.check(pg_temp.propose_reason(u, v_plan, NULL, repeat('x', 501), 1000000, 0, d)
      LIKE '22023 %', 'a name has at most 500 characters');
  PERFORM pg_temp.check(pg_temp.propose_reason(u, v_plan, NULL, 'Đà Lạt', 1000000, 0, pg_temp.today())
      LIKE '22023 %', 'the deadline is tomorrow or later');
  PERFORM pg_temp.check(pg_temp.propose_reason(u, v_plan, NULL, 'Đà Lạt', 1000000, 0, NULL)
      LIKE '22023 %', 'a goal plan needs a deadline');
  PERFORM pg_temp.check(pg_temp.propose_reason(u, v_plan, NULL, 'Đà Lạt', 0, 0, d)
      LIKE '22023 %', 'the target is above zero');
  PERFORM pg_temp.check(pg_temp.propose_reason(u, v_plan, NULL, 'Đà Lạt', 1000000.005, 0, d)
      LIKE '22023 %', 'the target is in cents');
  PERFORM pg_temp.check(pg_temp.propose_reason(u, v_plan, NULL, 'Đà Lạt', 10000000000000, 0, d)
      LIKE '22023 %', 'the target fits a money column');
  PERFORM pg_temp.check(pg_temp.propose_reason(u, v_plan, NULL, 'Đà Lạt', 1000000, 5, d)
      LIKE '22023 %', 'a new goal starts at 0');
  PERFORM pg_temp.check(pg_temp.propose_reason(u, v_plan, NULL, 'Đà Lạt', 1000000, 0, d, 100)
      LIKE '22023 %', 'no plan saved for a new goal');
  PERFORM pg_temp.check(pg_temp.propose_reason(u, v_plan, v_foreign, 'Của người khác', 1000000, 0, d)
      LIKE '22023 %', 'another user''s goal is refused');
  PERFORM pg_temp.check(pg_temp.propose_reason(u, v_plan, v_done, 'Xong', 1000000, 0, d)
      LIKE '22023 %', 'a completed goal is refused');
  PERFORM pg_temp.check(pg_temp.propose_reason(u, v_plan, -1, 'Đà Lạt', 1000000, 0, d)
      LIKE '22023 %', 'a missing goal is refused');
  PERFORM pg_temp.check(pg_temp.propose_reason(u, v_plan, v_goal, 'Đà Lạt', 6000000, 1000000, d, 2000000)
      LIKE '22023 %', 'X needs the current plan to name the goal');
  PERFORM pg_temp.check(pg_temp.propose_reason(u, v_plan, v_goal, 'Đà Lạt', 6000000, 1000000, d, 0)
      LIKE '22023 %', 'X is above zero');

  -- A goal that is not as the user reviewed it, PT409.
  PERFORM pg_temp.check(pg_temp.propose_reason(u, v_plan, v_goal, 'Đà Lạt 2', 6000000, 1000000, d)
      LIKE 'PT409 %', 'another name is a changed goal');
  PERFORM pg_temp.check(pg_temp.propose_reason(u, v_plan, v_goal, 'Đà Lạt', 6000001, 1000000, d)
      LIKE 'PT409 %', 'another target is a changed goal');
  PERFORM pg_temp.check(pg_temp.propose_reason(u, v_plan, v_goal, 'Đà Lạt', 6000000, 0, d)
      LIKE 'PT409 %', 'another current amount is a changed goal');
  PERFORM pg_temp.check(pg_temp.propose_reason(u, v_plan, v_goal, 'Đà Lạt', 6000000, 1000000, d + 1)
      LIKE 'PT409 %', 'a goal''s deadline is never replaced');
  PERFORM pg_temp.check(NOT EXISTS (SELECT 1 FROM public.budget_plan_proposals WHERE user_id = u),
    'a refusal stores nothing');

  -- What is stored.
  v_row := pg_temp.stored(pg_temp.propose_goal(u, v_plan, NULL, 'Đà Lạt', 1000000, 0, d));
  PERFORM pg_temp.check(v_row.kind = 'GOAL' AND v_row.goal_is_new AND v_row.goal_id IS NULL
    AND v_row.goal_name = 'Đà Lạt' AND v_row.goal_target_amount = 1000000
    AND v_row.goal_current_amount = 0 AND v_row.goal_target_date = d
    AND NOT v_row.goal_sets_target_date AND v_row.goal_saved_amount IS NULL,
    'a new goal is stored as reviewed');
  v_row := pg_temp.stored(pg_temp.propose_goal(u, v_plan, v_goal, 'Đà Lạt', 6000000, 1000000, d));
  PERFORM pg_temp.check(NOT v_row.goal_is_new AND v_row.goal_id = v_goal
    AND NOT v_row.goal_sets_target_date AND v_row.goal_target_date = d,
    'an existing goal keeps its deadline');
  v_row := pg_temp.stored(pg_temp.propose_goal(u, v_plan, v_undated, 'Laptop', 4000000, 0, d));
  PERFORM pg_temp.check(v_row.goal_id = v_undated AND v_row.goal_sets_target_date
    AND v_row.goal_target_date = d, 'an undated goal takes the deadline the user gave');
  UPDATE public.budget_plans SET goal_id = v_goal WHERE id = v_plan;
  PERFORM pg_temp.check(pg_temp.propose_reason(u, v_plan, v_goal, 'Đà Lạt', 6000000, 1000000, d, 1999999)
      LIKE '22023 %', 'X is the current plan''s savings target');
  v_row := pg_temp.stored(pg_temp.propose_goal(u, v_plan, v_goal, 'Đà Lạt', 6000000, 1000000, d, 2000000));
  PERFORM pg_temp.check(v_row.goal_saved_amount = 2000000, 'X is stored');

  -- The table's own rule: a purchase names no goal, a goal proposal has its
  -- fields, and a goal id may be NULL, as a deleted goal leaves it.
  PERFORM pg_temp.check(pg_temp.sqlstate(format($f$
    INSERT INTO public.budget_plan_proposals (
      user_id, plan_id, kind, plan_version, source_revision, local_date, amount,
      options, digest, algorithm_version, expires_at, idempotency_key,
      request_fingerprint, goal_name)
    VALUES (%L, %s, 'PURCHASE', 1, 0, CURRENT_DATE, 100, '[]', repeat('a', 64), 'test',
      now() + interval '10 minutes', gen_random_uuid(), repeat('b', 64), 'x')$f$,
    u, v_plan)) = '23514', 'the table refuses a purchase with a goal');
  PERFORM pg_temp.check(pg_temp.sqlstate(format($f$
    INSERT INTO public.budget_plan_proposals (
      user_id, plan_id, kind, plan_version, source_revision, local_date, amount,
      options, digest, algorithm_version, expires_at, idempotency_key,
      request_fingerprint, goal_is_new, goal_target_amount, goal_current_amount,
      goal_target_date, goal_sets_target_date)
    VALUES (%L, %s, 'GOAL', 1, 0, CURRENT_DATE, 100, '[]', repeat('a', 64), 'test',
      now() + interval '10 minutes', gen_random_uuid(), repeat('b', 64), true, 1, 0,
      CURRENT_DATE + 30, false)$f$,
    u, v_plan)) = '23514', 'the table refuses a goal proposal without its name');
  PERFORM pg_temp.check(pg_temp.forge(u, v_plan, NULL, false, 'Đà Lạt', 1, 0, d, false, NULL,
    '[]', 1) IS NOT NULL, 'the table allows a goal proposal whose goal was deleted');

  RAISE NOTICE 'Goal proposal storage checks passed';
END;
$$;

-- ---------------------------------------------------------------------------
-- A new goal: refusals, the plan from tomorrow, replay, keys and the cascade
-- ---------------------------------------------------------------------------
DO $$
DECLARE
  u1 constant uuid := gen_random_uuid();
  u2 constant uuid := gen_random_uuid();
  u3 constant uuid := gen_random_uuid();
  k1 constant uuid := gen_random_uuid();
  kx constant uuid := gen_random_uuid();
  d constant date := pg_temp.today() + 100;
  v_review constant jsonb := pg_temp.review(4000001, 0, 0, pg_temp.today() + 100);
  v_plan bigint;
  v_new bigint;
  v_goal bigint;
  v_id uuid;
  v_message bigint;
  v_receipt jsonb;
  v_again jsonb;
  v_before text;
  v_old_rows text;
  v_group jsonb;
BEGIN
  -- The review by hand: G = 4,000,001 over D = 100 days, n = 25, so the
  -- savings target is 4,000,001 x 25 / 100 = 1,000,000.25 and spendable
  -- 2,500,000 - 1,000,000.25. Its groups cut needs, with food's last day
  -- taking the remainder: 1,199,999.80 - 47,999.99 x 24 = 48,000.04.
  PERFORM pg_temp.check(v_review ->> 'savings_target' = '1000000.25'
    AND v_review ->> 'carry' = '2500000.00' AND v_review ->> 'fixed_new' = '900000.00'
    AND v_review ->> 'total_income' = '3400000.00'
    AND v_review ->> 'spendable_budget' = '1499999.75'
    AND v_review ->> 'survival_floor' = '36000.00'
    AND v_review ->> 'level' = 'CUT_NEEDS' AND (v_review ->> 'duration_days')::int = 25
    AND v_review -> 'groups' -> 0 ->> 'daily_amount' = '47999.99'
    AND v_review -> 'groups' -> 0 ->> 'last_day_amount' = '48000.04',
    'the example''s review is the hand computed one');

  v_plan := pg_temp.setup(u1);
  PERFORM pg_temp.setup(u2);
  v_id := pg_temp.propose_goal(u1, v_plan, NULL, 'Đà Lạt', 4000001, 0, d);
  v_before := pg_temp.snapshot(u1);
  SELECT string_agg(concat_ws(',', id, alloc_date, group_key, amount), ';' ORDER BY id)
    INTO v_old_rows FROM public.daily_allocations WHERE plan_id = v_plan;

  -- Refusals before any write.
  PERFORM pg_temp.check(pg_temp.reason(u1, v_id, 'CANCEL') LIKE '22023 %',
    'only an apply chip confirms');
  PERFORM pg_temp.check(pg_temp.confirm_reason(u1, v_id, 'APPLY',
      pg_temp.tap(u1, v_id, 'APPLY'), NULL) LIKE '22023 %', 'a key is required');
  PERFORM pg_temp.check(pg_temp.confirm_reason(u1, v_id, 'APPLY',
      pg_temp.message(u1, 'Áp dụng đi'), k1) LIKE '22023 %', 'a message without the token is no consent');
  PERFORM pg_temp.check(pg_temp.confirm_reason(u1, v_id, 'APPLY',
      pg_temp.message(u1, '(mã đề xuất ' || v_id || '/APPLY)', 'assistant'), k1) LIKE '22023 %',
    'an assistant message is no consent');
  PERFORM pg_temp.check(pg_temp.confirm_reason(u1, v_id, 'APPLY',
      pg_temp.tap(u2, v_id, 'APPLY'), k1) LIKE '22023 %', 'another user''s message is no consent');
  PERFORM pg_temp.check(pg_temp.reason(u1, v_id, 'APPLY_BELOW_FLOOR') LIKE '22023 %',
    'an option the proposal does not offer is refused');
  PERFORM pg_temp.check(pg_temp.reason(u2, v_id) LIKE '42501 %',
    'another user''s proposal is not theirs to confirm');
  PERFORM pg_temp.check(pg_temp.snapshot(u1) = v_before, 'a refusal writes nothing');

  -- The tapped chip: the goal, the plan from tomorrow and its rows.
  v_message := pg_temp.tap(u1, v_id, 'APPLY');
  v_receipt := pg_temp.confirm(u1, v_id, 'APPLY', v_message, k1);
  v_new := (v_receipt ->> 'plan_id')::bigint;
  v_goal := (v_receipt ->> 'goal_id')::bigint;
  PERFORM pg_temp.check((v_receipt ->> 'replaced_plan_id')::bigint = v_plan
    AND (v_receipt ->> 'goal_created')::boolean
    AND (v_receipt ->> 'start_date')::date = pg_temp.today() + 1
    AND (v_receipt ->> 'duration_days')::int = 25
    AND (v_receipt ->> 'savings_target')::numeric = 1000000.25
    AND (v_receipt ->> 'daily_allowance_before')::numeric = 100000
    AND (v_receipt ->> 'daily_allowance_after')::numeric = 59999.99
    AND v_receipt ->> 'level' = 'CUT_NEEDS'
    AND v_receipt -> 'saved_amount' = 'null'::jsonb
    AND v_receipt -> 'groups' = v_review -> 'groups',
    'the receipt holds the reviewed plan');
  PERFORM pg_temp.check(EXISTS (
    SELECT 1 FROM public.saving_goals g
     WHERE g.id = v_goal AND g.user_id = u1 AND g.name = 'Đà Lạt'
       AND g.target_amount = 4000001 AND g.current_amount = 0 AND g.target_date = d
       AND g.status = 'in_progress'), 'the new goal is created as reviewed');
  PERFORM pg_temp.check(EXISTS (
    SELECT 1 FROM public.budget_plans b
     WHERE b.id = v_new AND b.user_id = u1 AND b.status = 'ACTIVE' AND b.plan_version = 1
       AND b.title = 'Mục tiêu: Đà Lạt' AND b.config_version = 'goal-plan-v1'
       AND b.idempotency_key = k1 AND b.goal_id = v_goal
       AND b.start_date = pg_temp.today() + 1 AND b.duration_days = 25
       AND b.total_income = 3400000 AND b.fixed_expenses = 900000
       AND b.savings_target = 1000000.25 AND b.spendable_budget = 1499999.75
       AND b.daily_allowance = 59999.99 AND b.survival_floor = 36000),
    'the goal plan starts tomorrow with the reviewed figures');
  PERFORM pg_temp.check(
    (SELECT count(*) FROM public.daily_allocations WHERE plan_id = v_new) = 75
    AND NOT EXISTS (SELECT 1 FROM public.daily_allocations
                     WHERE plan_id = v_new
                       AND (alloc_date <> pg_temp.today() + day_index OR day_index > 25)),
    'one row a group a day, from tomorrow to the old plan''s last day');
  FOR v_group IN SELECT g FROM jsonb_array_elements(v_review -> 'groups') g LOOP
    PERFORM pg_temp.check(
      (SELECT sum(amount) FROM public.daily_allocations
        WHERE plan_id = v_new AND group_key = v_group ->> 'group_key')
        = (v_group ->> 'total_amount')::numeric
      AND NOT EXISTS (SELECT 1 FROM public.daily_allocations
                       WHERE plan_id = v_new AND group_key = v_group ->> 'group_key'
                         AND (pillar <> v_group ->> 'pillar'
                              OR amount <> CASE WHEN day_index < 25
                                                THEN (v_group ->> 'daily_amount')::numeric
                                                ELSE (v_group ->> 'last_day_amount')::numeric END)),
      'the rows of ' || (v_group ->> 'group_key') || ' are the review''s and sum to its total');
  END LOOP;
  PERFORM pg_temp.check(
    (SELECT amount FROM public.daily_allocations
      WHERE plan_id = v_new AND group_key = 'food' AND day_index = 25) = 48000.04
    AND (SELECT amount FROM public.daily_allocations
          WHERE plan_id = v_new AND group_key = 'food' AND day_index = 24) = 47999.99
    AND (SELECT sum(amount) FROM public.daily_allocations WHERE plan_id = v_new) = 1499999.75,
    'the last day takes the remainder and the rows sum to the spendable budget');
  PERFORM pg_temp.check(EXISTS (
    SELECT 1 FROM public.budget_plan_proposals p
      JOIN public.budget_plan_events e ON e.id = p.applied_event_id
     WHERE p.id = v_id AND p.status = 'APPLIED'
       AND e.event_type = 'GOAL_APPLIED' AND e.plan_id = v_new AND e.user_id = u1
       AND e.idempotency_key = k1 AND e.request_fingerprint ~ '^[0-9a-f]{64}$'
       AND (e.before_state ->> 'plan_id')::bigint = v_plan
       AND e.proposal = v_review -> 'groups' AND e.accepted = v_review -> 'groups'
       AND e.result = v_receipt),
    'the proposal is APPLIED with a GOAL_APPLIED event on the new plan');
  PERFORM pg_temp.check(EXISTS (
    SELECT 1 FROM public.budget_plans
     WHERE id = v_plan AND status = 'ACTIVE' AND plan_version = 1 AND goal_id IS NULL
       AND duration_days = 30)
    AND (SELECT string_agg(concat_ws(',', id, alloc_date, group_key, amount), ';' ORDER BY id)
           FROM public.daily_allocations WHERE plan_id = v_plan) = v_old_rows,
    'the plan it replaces is not written');
  PERFORM pg_temp.check(public.current_budget_plan_id(u1, pg_temp.today()) = v_plan
    AND public.current_budget_plan_id(u1, pg_temp.today() + 1) = v_new
    AND public.current_budget_plan_id(u1, pg_temp.today() + 25) = v_new
    AND public.current_budget_plan_id(u1, pg_temp.today() + 26) IS NULL,
    'the old plan is current until midnight, the goal plan from tomorrow');

  -- Idempotency: the same key and chip replay, even past the TTL; another
  -- key or another chip under the key is a conflict.
  UPDATE public.budget_plan_proposals
     SET created_at = now() - interval '1 hour', expires_at = now() - interval '1 minute'
   WHERE id = v_id;
  v_again := pg_temp.confirm(u1, v_id, 'APPLY', pg_temp.tap(u1, v_id, 'APPLY'), k1);
  PERFORM pg_temp.check(v_again = v_receipt
    AND (SELECT count(*) FROM public.budget_plans WHERE user_id = u1) = 2
    AND (SELECT count(*) FROM public.saving_goals WHERE user_id = u1) = 1
    AND (SELECT count(*) FROM public.budget_plan_events WHERE user_id = u1) = 1,
    'the same key replays the receipt and writes nothing');
  PERFORM pg_temp.check(pg_temp.reason(u1, v_id) LIKE 'PT409 Đề xuất đã được áp dụng.%',
    'an applied proposal is a conflict under another key');
  PERFORM pg_temp.check(pg_temp.confirm_reason(u1, v_id, 'APPLY_BELOW_FLOOR',
      pg_temp.tap(u1, v_id, 'APPLY_BELOW_FLOOR'), k1)
      LIKE 'PT409 Khóa xác nhận đã dùng cho yêu cầu khác.%',
    'the key answers for its own request only');

  -- The cascade: the owner, who may only read plans, deletes the goal the
  -- new plan names; the plan forgets it and stays.
  PERFORM pg_temp.check(pg_temp.delete_goal(u1, v_goal) = 'OK',
    'a goal a plan names stays deletable through the authenticated role');
  PERFORM pg_temp.check(EXISTS (SELECT 1 FROM public.budget_plans
                                 WHERE id = v_new AND goal_id IS NULL AND status = 'ACTIVE'),
    'the plan stays and forgets the goal');

  -- A key a plan already holds, from create_budget_plan, is a clear conflict.
  v_plan := pg_temp.setup(u3);
  PERFORM pg_temp.create_plan(u3, pg_temp.today() - 40, kx);
  v_id := pg_temp.propose_goal(u3, v_plan, NULL, 'Đà Lạt', 4000001, 0, d);
  v_before := pg_temp.snapshot(u3);
  PERFORM pg_temp.check(pg_temp.confirm_reason(u3, v_id, 'APPLY', pg_temp.tap(u3, v_id, 'APPLY'), kx)
      LIKE 'PT409 Khóa xác nhận đã dùng cho yêu cầu khác.%',
    'a key another plan holds is refused, not a unique violation');
  PERFORM pg_temp.check(pg_temp.snapshot(u3) = v_before, 'and writes nothing');

  RAISE NOTICE 'Goal plan confirmation of a new goal checks passed';
END;
$$;

-- ---------------------------------------------------------------------------
-- An existing goal: "đã để dành X", and a deadline the goal lacked
-- ---------------------------------------------------------------------------
DO $$
DECLARE
  u4 constant uuid := gen_random_uuid();
  u5 constant uuid := gen_random_uuid();
  d constant date := pg_temp.today() + 100;
  v_plan bigint;
  v_goal bigint;
  v_other bigint;
  v_id uuid;
  v_receipt jsonb;
BEGIN
  -- G after X = 6,000,000 - 1,000,000 - 2,000,000 = 3,000,000 over D = 100
  -- days: 3,000,000 x 25 / 100 = 750,000.
  v_plan := pg_temp.setup(u4);
  INSERT INTO public.saving_goals (user_id, name, target_amount, current_amount, target_date)
  VALUES (u4, 'Đà Lạt', 6000000, 1000000, d) RETURNING id INTO v_goal;
  UPDATE public.budget_plans SET goal_id = v_goal WHERE id = v_plan;

  -- X the confirmation reads again: a stored X that is not the plan's.
  v_id := pg_temp.forge(u4, v_plan, v_goal, false, 'Đà Lạt', 6000000, 1000000, d, false, 5,
    pg_temp.options(pg_temp.review(6000000, 1000000, 5, d)),
    (pg_temp.review(6000000, 1000000, 5, d) ->> 'savings_target')::numeric);
  PERFORM pg_temp.check(pg_temp.reason(u4, v_id) LIKE 'PT409 Khoản đã để dành không khớp kế hoạch%',
    'X must be the current plan''s savings target for this goal');
  -- The plan's own savings target, claimed for a goal the plan does not name.
  INSERT INTO public.saving_goals (user_id, name, target_amount, current_amount, target_date)
  VALUES (u4, 'Laptop', 6000000, 1000000, d) RETURNING id INTO v_other;
  v_id := pg_temp.forge(u4, v_plan, v_other, false, 'Laptop', 6000000, 1000000, d, false, 2000000,
    pg_temp.options(pg_temp.review(6000000, 1000000, 2000000, d)),
    (pg_temp.review(6000000, 1000000, 2000000, d) ->> 'savings_target')::numeric);
  PERFORM pg_temp.check(pg_temp.reason(u4, v_id) LIKE 'PT409 Khoản đã để dành không khớp kế hoạch%',
    'X is what the plan saved for this goal, not for another');

  v_id := pg_temp.propose_goal(u4, v_plan, v_goal, 'Đà Lạt', 6000000, 1000000, d, 2000000);
  v_receipt := pg_temp.apply(u4, v_id);
  PERFORM pg_temp.check(NOT (v_receipt ->> 'goal_created')::boolean
    AND (v_receipt ->> 'goal_id')::bigint = v_goal
    AND (v_receipt ->> 'saved_amount')::numeric = 2000000
    AND (v_receipt ->> 'goal_current_amount')::numeric = 3000000
    AND (v_receipt ->> 'savings_target')::numeric = 750000,
    'X is added before G is recomputed');
  PERFORM pg_temp.check(EXISTS (SELECT 1 FROM public.saving_goals
                                 WHERE id = v_goal AND current_amount = 3000000 AND target_date = d)
    AND EXISTS (SELECT 1 FROM public.budget_plans
                 WHERE id = (v_receipt ->> 'plan_id')::bigint AND goal_id = v_goal
                   AND savings_target = 750000)
    AND EXISTS (SELECT 1 FROM public.budget_plan_events
                 WHERE plan_id = (v_receipt ->> 'plan_id')::bigint
                   AND (before_state -> 'goal' ->> 'current_amount')::numeric = 1000000
                   AND (after_state -> 'goal' ->> 'current_amount')::numeric = 3000000),
    'the goal holds X and the new plan names the goal');

  -- An undated goal: the deadline the user gave is written while the goal
  -- still has none; a deadline set meanwhile, even the same one, is a change.
  v_plan := pg_temp.setup(u5);
  INSERT INTO public.saving_goals (user_id, name, target_amount, current_amount, target_date)
  VALUES (u5, 'Laptop', 4000001, 0, NULL) RETURNING id INTO v_goal;
  v_id := pg_temp.propose_goal(u5, v_plan, v_goal, 'Laptop', 4000001, 0, d);
  UPDATE public.saving_goals SET target_date = d + 10 WHERE id = v_goal;
  PERFORM pg_temp.check(pg_temp.reason(u5, v_id) LIKE 'PT409 Mục tiêu đã thay đổi%',
    'a deadline set after the preview is a change');
  UPDATE public.saving_goals SET target_date = d WHERE id = v_goal;
  PERFORM pg_temp.check(pg_temp.reason(u5, v_id) LIKE 'PT409 Mục tiêu đã thay đổi%',
    'even the same deadline set after the preview is a change');
  UPDATE public.saving_goals SET target_date = NULL WHERE id = v_goal;
  v_receipt := pg_temp.apply(u5, v_id);
  PERFORM pg_temp.check(EXISTS (SELECT 1 FROM public.saving_goals
                                 WHERE id = v_goal AND target_date = d AND current_amount = 0)
    AND (v_receipt ->> 'goal_target_date')::date = d,
    'the deadline the user gave is written');

  RAISE NOTICE 'Goal plan confirmation of an existing goal checks passed';
END;
$$;

-- ---------------------------------------------------------------------------
-- A goal changed or deleted between the preview and the tap
-- ---------------------------------------------------------------------------
DO $$
DECLARE
  u6 constant uuid := gen_random_uuid();
  d constant date := pg_temp.today() + 100;
  v_plan bigint;
  v_goal bigint;
  v_id uuid;
  v_change text;
  v_before text;
BEGIN
  v_plan := pg_temp.setup(u6);
  INSERT INTO public.saving_goals (user_id, name, target_amount, current_amount, target_date)
  VALUES (u6, 'Đà Lạt', 6000000, 1000000, d) RETURNING id INTO v_goal;
  v_id := pg_temp.propose_goal(u6, v_plan, v_goal, 'Đà Lạt', 6000000, 1000000, d);
  v_before := pg_temp.snapshot(u6);
  -- Each change, then back to the reviewed goal.
  FOREACH v_change IN ARRAY ARRAY[
    'name = ''Đà Lạt 2''', 'target_amount = 6000001', 'current_amount = 1000001',
    'target_date = target_date + 1', 'status = ''completed''', 'status = ''cancelled'''
  ] LOOP
    EXECUTE format('UPDATE public.saving_goals SET %s WHERE id = %s', v_change, v_goal);
    PERFORM pg_temp.check(pg_temp.reason(u6, v_id) LIKE 'PT409 Mục tiêu đã thay đổi%',
      'a goal changed after the preview is a conflict: ' || v_change);
    UPDATE public.saving_goals
       SET name = 'Đà Lạt', target_amount = 6000000, current_amount = 1000000,
           target_date = d, status = 'in_progress'
     WHERE id = v_goal;
  END LOOP;
  PERFORM pg_temp.check(pg_temp.snapshot(u6) = v_before, 'a changed goal writes nothing');

  -- The owner deletes the goal: the proposal forgets it, and the tap is a
  -- conflict, not an error of the table.
  PERFORM pg_temp.check(pg_temp.delete_goal(u6, v_goal) = 'OK', 'the goal is deleted');
  PERFORM pg_temp.check(EXISTS (SELECT 1 FROM public.budget_plan_proposals
                                 WHERE id = v_id AND goal_id IS NULL AND status = 'ACTIVE'),
    'the proposal forgets the deleted goal');
  PERFORM pg_temp.check(pg_temp.reason(u6, v_id) LIKE 'PT409 Mục tiêu đã thay đổi%',
    'a goal deleted after the preview is a conflict');

  RAISE NOTICE 'Goal plan changed goal checks passed';
END;
$$;

-- ---------------------------------------------------------------------------
-- The plan it replaces, the stored option and the floor
-- ---------------------------------------------------------------------------
DO $$
DECLARE
  d constant date := pg_temp.today() + 100;
  v_review constant jsonb := pg_temp.review(4000001, 0, 0, pg_temp.today() + 100);
  v_below constant jsonb := pg_temp.review(2000000, 0, 0, pg_temp.today() + 20);
  v_plan bigint;
  v_goal bigint;
  v_id uuid;
  v_receipt jsonb;
  v_user uuid;
BEGIN
  -- Another plan became current today.
  v_user := gen_random_uuid();
  v_plan := pg_temp.setup(v_user);
  v_id := pg_temp.propose_goal(v_user, v_plan, NULL, 'Đà Lạt', 4000001, 0, d);
  INSERT INTO public.budget_plans (user_id, status, total_income, duration_days, start_date,
    spendable_budget, daily_allowance)
  VALUES (v_user, 'ACTIVE', 1000, 10, pg_temp.today(), 1000, 100);
  PERFORM pg_temp.restamp(v_id);
  PERFORM pg_temp.check(pg_temp.reason(v_user, v_id)
      LIKE 'PT409 Kế hoạch không còn là kế hoạch hiện tại%',
    'the proposal''s plan must still be the current one');

  -- An open plan starts after today.
  v_user := gen_random_uuid();
  v_plan := pg_temp.setup(v_user);
  v_id := pg_temp.propose_goal(v_user, v_plan, NULL, 'Đà Lạt', 4000001, 0, d);
  INSERT INTO public.budget_plans (user_id, status, total_income, duration_days, start_date,
    spendable_budget, daily_allowance)
  VALUES (v_user, 'ACTIVE', 1000, 10, pg_temp.today() + 3, 1000, 100);
  PERFORM pg_temp.restamp(v_id);
  PERFORM pg_temp.check(pg_temp.reason(v_user, v_id) LIKE 'PT409 Đã có kế hoạch bắt đầu sau hôm nay%',
    'an open plan starting later would beat or tie the goal plan');

  -- Today's allocation is incomplete.
  v_user := gen_random_uuid();
  v_plan := pg_temp.setup(v_user);
  v_id := pg_temp.propose_goal(v_user, v_plan, NULL, 'Đà Lạt', 4000001, 0, d);
  DELETE FROM public.daily_allocations
   WHERE plan_id = v_plan AND alloc_date = pg_temp.today() AND group_key = 'lifestyle';
  PERFORM pg_temp.restamp(v_id);
  PERFORM pg_temp.check(pg_temp.reason(v_user, v_id) LIKE 'PT409 Kế hoạch thiếu phân bổ hôm nay%',
    'today''s three groups are needed');

  -- The stored option is not what the database computes.
  v_user := gen_random_uuid();
  v_plan := pg_temp.setup(v_user);
  PERFORM pg_temp.check(pg_temp.reason(v_user, pg_temp.propose_goal(v_user, v_plan, NULL, 'Đà Lạt',
      4000001, 0, d, p_options => pg_temp.options(v_review || '{"savings_target": "1.00"}')))
      LIKE 'PT409 Phương án đã thay đổi%', 'a review the database does not compute is refused');
  PERFORM pg_temp.check(pg_temp.reason(v_user, pg_temp.propose_goal(v_user, v_plan, NULL, 'Đà Lạt',
      4000001, 0, d, p_options => pg_temp.options(v_review, 'APPLY', '2570000.01')))
      LIKE 'PT409 Phương án đã thay đổi%', 'another R is refused');
  PERFORM pg_temp.check(pg_temp.reason(v_user, pg_temp.propose_goal(v_user, v_plan, NULL, 'Đà Lạt',
      4000001, 0, d, p_options => pg_temp.options(v_review, 'APPLY', 'nhiều')))
      LIKE 'PT409 Phương án đã thay đổi%', 'an R that is no amount is refused');
  PERFORM pg_temp.check(pg_temp.reason(v_user, pg_temp.propose_goal(v_user, v_plan, NULL, 'Đà Lạt',
      4000001, 0, d, p_amount => 1)) LIKE 'PT409 Phương án đã thay đổi%',
    'the amount is the savings target');
  PERFORM pg_temp.check(pg_temp.reason(v_user, pg_temp.propose_goal(v_user, v_plan, NULL, 'Đà Lạt',
      9000000, 0, pg_temp.today() + 20)) LIKE '22023 Lựa chọn không áp dụng được.%',
    'an infeasible review applies nothing even when it matches');
  INSERT INTO public.saving_goals (user_id, name, target_amount, current_amount, target_date)
  VALUES (v_user, 'Đủ rồi', 1000000, 1000000, d) RETURNING id INTO v_goal;
  PERFORM pg_temp.check(pg_temp.reason(v_user, pg_temp.propose_goal(v_user, v_plan, v_goal, 'Đủ rồi',
      1000000, 1000000, d)) LIKE '22023 Lựa chọn không áp dụng được.%',
    'a reached goal applies nothing');
  PERFORM pg_temp.check(pg_temp.reason(v_user, pg_temp.forge(v_user, v_plan, NULL, true, 'Mới',
      1000000, 5, d, false, NULL, pg_temp.options(pg_temp.review(1000000, 5, 0, d)),
      (pg_temp.review(1000000, 5, 0, d) ->> 'savings_target')::numeric))
      LIKE '22023 Mục tiêu không hợp lệ.%', 'a stored new goal not at 0 is refused');
  PERFORM pg_temp.check(pg_temp.reason(v_user, pg_temp.forge(v_user, v_plan, NULL, true, 'Mới',
      1000000, 0, pg_temp.today(), false, NULL, '[{"option_id": "APPLY", "action": "APPLY"}]', 1))
      LIKE '22023 Mục tiêu không hợp lệ.%', 'a stored new goal due today is refused');

  -- The floor: spendable 2,500,000 - 2,000,000 = 500,000 is below
  -- 36,000 x 25 = 900,000, so only the floor chip is consent.
  PERFORM pg_temp.check(v_below ->> 'level' = 'BELOW_FLOOR'
    AND (v_below ->> 'below_floor')::boolean, 'the example''s floor case is below the floor');
  PERFORM pg_temp.check(pg_temp.reason(v_user, pg_temp.propose_goal(v_user, v_plan, NULL, 'Gấp',
      2000000, 0, pg_temp.today() + 20,
      p_options => pg_temp.options(v_below, 'APPLY') || pg_temp.options(v_below, 'APPLY_BELOW_FLOOR')))
      LIKE '22023 Cần xác nhận cảnh báo dưới sàn sống%',
    'below the floor the plain chip is no consent');
  PERFORM pg_temp.check(pg_temp.reason(v_user, pg_temp.propose_goal(v_user, v_plan, NULL, 'Gấp',
      2000000, 0, pg_temp.today() + 20, p_below => false,
      p_options => pg_temp.options(v_below, 'APPLY')))
      LIKE 'PT409 Mức sàn sống đã thay đổi%',
    'a proposal stored without the floor flag is refused below the floor');
  v_receipt := pg_temp.apply(v_user, pg_temp.propose_goal(v_user, v_plan, NULL, 'Gấp',
    2000000, 0, pg_temp.today() + 20), 'APPLY_BELOW_FLOOR');
  PERFORM pg_temp.check(v_receipt ->> 'level' = 'BELOW_FLOOR'
    AND (v_receipt ->> 'below_floor')::boolean
    AND (v_receipt ->> 'savings_target')::numeric = 2000000,
    'the floor chip applies the plan below the floor');

  RAISE NOTICE 'Goal plan replaced plan, option and floor checks passed';
END;
$$;

-- ---------------------------------------------------------------------------
-- The shared claim, as the goal confirmation meets it
-- ---------------------------------------------------------------------------
DO $$
DECLARE
  u constant uuid := gen_random_uuid();
  d constant date := pg_temp.today() + 100;
  v_plan bigint;
  v_id uuid;
BEGIN
  v_plan := pg_temp.setup(u);

  -- A purchase proposal, stored as the function stores it.
  INSERT INTO public.budget_plan_proposals (
    user_id, plan_id, kind, plan_version, source_revision, local_date, amount,
    options, digest, algorithm_version, expires_at, idempotency_key, request_fingerprint)
  VALUES (u, v_plan, 'PURCHASE', 1,
    (SELECT revision FROM public.finance_revisions WHERE user_id = u), pg_temp.today(), 100,
    '[{"option_id": "APPLY", "action": "APPLY"}]', repeat('a', 64), 'rebalance-proposal-v1',
    now() + interval '10 minutes', gen_random_uuid(), repeat('f', 64))
  RETURNING id INTO v_id;
  PERFORM pg_temp.check(pg_temp.reason(u, v_id) LIKE '22023 Đề xuất không thuộc loại này.%',
    'a purchase proposal is not a goal plan');

  v_id := pg_temp.propose_goal(u, v_plan, NULL, 'Đà Lạt', 4000001, 0, d);
  UPDATE public.budget_plan_proposals SET created_at = now() + interval '1 second' WHERE id = v_id;
  PERFORM pg_temp.check(pg_temp.reason(u, v_id) LIKE '22023 Hãy bấm lựa chọn%',
    'a message older than the proposal is no consent');

  v_id := pg_temp.propose_goal(u, v_plan, NULL, 'Đà Lạt', 4000001, 0, d);
  UPDATE public.budget_plan_proposals SET status = 'CANCELLED' WHERE id = v_id;
  PERFORM pg_temp.check(pg_temp.reason(u, v_id) LIKE 'PT409 Đề xuất đã bị hủy%',
    'a cancelled proposal is a conflict');

  v_id := pg_temp.propose_goal(u, v_plan, NULL, 'Đà Lạt', 4000001, 0, d);
  UPDATE public.budget_plan_proposals
     SET created_at = now() - interval '20 minutes', expires_at = now() - interval '1 minute'
   WHERE id = v_id;
  PERFORM pg_temp.check(pg_temp.reason(u, v_id) LIKE 'PT409 Đề xuất đã hết hạn%',
    'an expired proposal is a conflict');

  v_id := pg_temp.propose_goal(u, v_plan, NULL, 'Đà Lạt', 4000001, 0, d);
  UPDATE public.budget_plan_proposals SET local_date = local_date - 1 WHERE id = v_id;
  PERFORM pg_temp.check(pg_temp.reason(u, v_id) LIKE 'PT409 Đã sang ngày mới%',
    'a proposal of another day is a conflict');

  v_id := pg_temp.propose_goal(u, v_plan, NULL, 'Đà Lạt', 4000001, 0, d);
  INSERT INTO public.transactions (user_id, account_id, amount, transaction_type, transaction_date)
  VALUES (u, pg_temp.wallet(u), 10, 'expense', now());
  PERFORM pg_temp.check(pg_temp.reason(u, v_id) LIKE 'PT409 Dữ liệu tài chính đã thay đổi%',
    'a finance write after the preview is a conflict');

  v_id := pg_temp.propose_goal(u, v_plan, NULL, 'Đà Lạt', 4000001, 0, d);
  UPDATE public.budget_plans SET plan_version = 2 WHERE id = v_plan;
  PERFORM pg_temp.check(pg_temp.reason(u, v_id) LIKE 'PT409 Kế hoạch đã thay đổi%',
    'a new version of the plan is a conflict');

  RAISE NOTICE 'Goal plan claim checks passed';
END;
$$;

-- ---------------------------------------------------------------------------
-- Category limits of the month of tomorrow
-- ---------------------------------------------------------------------------
-- A wants limit of 250,000 holds lifestyle at 10,000 a day, so needs get
-- 1,499,999.75 - 250,000. Limits of other months, and a pillar budget without
-- a category, would refuse the plan if they were read.
DO $$
DECLARE
  u constant uuid := gen_random_uuid();
  d constant date := pg_temp.today() + 100;
  v_month constant date := date_trunc('month', (pg_temp.today() + 1)::timestamp)::date;
  v_review constant jsonb := pg_temp.review(4000001, 0, 0, pg_temp.today() + 100, 0, 250000);
  v_plan bigint;
  v_wants bigint;
  v_receipt jsonb;
BEGIN
  PERFORM pg_temp.check(v_review -> 'groups' -> 2 ->> 'total_amount' = '250000.00'
    AND v_review -> 'groups' -> 0 ->> 'total_amount' = '999999.80',
    'the limit holds lifestyle at its floor');
  v_plan := pg_temp.setup(u);
  INSERT INTO public.categories (user_id, name, pillar) VALUES (u, 'Giải trí', 'wants')
  RETURNING id INTO v_wants;
  INSERT INTO public.budgets (user_id, category_id, month_year, limit_amount) VALUES
    (u, v_wants, v_month, 250000),
    (u, v_wants, (v_month - interval '1 month')::date, 99999999),
    (u, v_wants, (v_month + interval '1 month')::date, 99999999);
  INSERT INTO public.budgets (user_id, pillar, month_year, limit_amount)
  VALUES (u, 'wants', v_month, 99999999);
  v_receipt := pg_temp.apply(u, pg_temp.propose_goal(u, v_plan, NULL, 'Đà Lạt', 4000001, 0, d,
    p_wants => 250000));
  PERFORM pg_temp.check(v_receipt -> 'groups' = v_review -> 'groups'
    AND (SELECT sum(amount) FROM public.daily_allocations
          WHERE plan_id = (v_receipt ->> 'plan_id')::bigint AND group_key = 'lifestyle') = 250000,
    'the category limits of tomorrow''s month hold the plan');

  RAISE NOTICE 'Goal plan category limit checks passed';
END;
$$;

ROLLBACK;
