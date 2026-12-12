-- Goal plan confirmations under real concurrency (ADR 0018), the two lock
-- paths of confirm_goal_plan_proposal: an existing goal is locked before the
-- shared claim, a new goal has no row to lock and goes straight to the claim.
-- The races are made as in proposal_races_test.sql: a gate session holds the
-- row the calls contend for, racer A is sent and waits on it, then racer B,
-- and only then does the gate commit, so A always goes first. dblink lives in
-- its own schema for the length of this file; every case commits fresh users,
-- deleted at the end with everything they own.
--
-- The example: day 5 of a 30-day plan, 400,000 spent on day 2, groups food
-- 60,000 / transport 15,000 / lifestyle 25,000 a day. R = 2,600,000, nothing
-- spent today, so carry = 2,500,000, and fixed_new = 3,000,000.

DROP SCHEMA IF EXISTS goal_race_dblink CASCADE;
CREATE SCHEMA goal_race_dblink;
CREATE EXTENSION dblink WITH SCHEMA goal_race_dblink;
CREATE TEMP TABLE race_users (id uuid PRIMARY KEY);

CREATE FUNCTION pg_temp.check(p_ok boolean, p_label text) RETURNS void LANGUAGE plpgsql AS $$
BEGIN
  IF p_ok IS NOT TRUE THEN
    RAISE EXCEPTION 'Goal plan race check failed: %', p_label;
  END IF;
END;
$$;

CREATE FUNCTION pg_temp.today() RETURNS date LANGUAGE sql AS $$
  SELECT (now() AT TIME ZONE 'Asia/Ho_Chi_Minh')::date
$$;

-- A case previews and confirms on one Vietnam day: it starts only with ten
-- minutes of the day left, and otherwise after midnight.
CREATE FUNCTION pg_temp.start_case() RETURNS void LANGUAGE plpgsql AS $$
DECLARE
  v_left interval := date_trunc('day', clock_timestamp() AT TIME ZONE 'Asia/Ho_Chi_Minh')
    + interval '1 day' - (clock_timestamp() AT TIME ZONE 'Asia/Ho_Chi_Minh');
BEGIN
  IF v_left < interval '10 minutes' THEN
    PERFORM pg_sleep(extract(epoch FROM v_left) + 2);
  END IF;
END;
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

CREATE FUNCTION pg_temp.setup(p_user uuid) RETURNS bigint LANGUAGE plpgsql AS $$
DECLARE
  v_plan bigint;
  v_start date := pg_temp.today() - 4;
BEGIN
  INSERT INTO race_users VALUES (p_user);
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
  INSERT INTO public.transactions (user_id, account_id, amount, transaction_type, transaction_date)
  VALUES (p_user, pg_temp.wallet(p_user), 400000, 'expense',
          (v_start + 1)::timestamp AT TIME ZONE 'Asia/Ho_Chi_Minh' + interval '12 hours');
  RETURN v_plan;
END;
$$;

CREATE FUNCTION pg_temp.goal(p_user uuid) RETURNS bigint LANGUAGE sql AS $$
  INSERT INTO public.saving_goals (user_id, name, target_amount, current_amount, target_date)
  VALUES (p_user, 'Đà Lạt', 4000001, 0, pg_temp.today() + 100)
  RETURNING id
$$;

-- Stores the goal plan proposal the backend would for 4,000,001 due in 100
-- days, as the user: the existing goal p_goal, or a new one when NULL.
CREATE FUNCTION pg_temp.propose(p_user uuid, p_plan bigint, p_goal bigint) RETURNS uuid
LANGUAGE plpgsql AS $$
DECLARE
  v_review jsonb := public.goal_plan_allocation(
    pg_temp.today(), pg_temp.today() + 25, pg_temp.today() + 100, 2600000,
    60000, 15000, 25000, 0, 3000000, 0, 4000001, 0, 0, 0, 0);
  v_below boolean := (v_review ->> 'below_floor')::boolean;
  v_row public.budget_plan_proposals;
BEGIN
  PERFORM pg_temp.as_user(p_user);
  SET LOCAL ROLE authenticated;
  SELECT * INTO v_row FROM public.create_budget_plan_proposal(
    p_kind => 'GOAL', p_plan_id => p_plan, p_plan_version => 1,
    p_source_revision => (SELECT revision FROM public.finance_revisions WHERE user_id = p_user),
    p_local_date => pg_temp.today(),
    p_amount => (v_review ->> 'savings_target')::numeric,
    p_options => jsonb_build_array(jsonb_build_object(
      'option_id', CASE WHEN v_below THEN 'APPLY_BELOW_FLOOR' ELSE 'APPLY' END,
      'action', 'APPLY', 'review', v_review, 'remaining_balance', '2600000.00')),
    p_digest => repeat('a', 64), p_algorithm_version => 'goal-plan-v1',
    p_floor_acknowledgement_required => v_below,
    p_idempotency_key => gen_random_uuid(), p_request_fingerprint => repeat('f', 64),
    p_goal_id => p_goal, p_goal_name => 'Đà Lạt', p_goal_target_amount => 4000001,
    p_goal_current_amount => 0, p_goal_target_date => pg_temp.today() + 100);
  RESET ROLE;
  RETURN v_row.id;
END;
$$;

CREATE FUNCTION pg_temp.option_of(p_proposal uuid) RETURNS text LANGUAGE sql AS $$
  SELECT CASE WHEN floor_acknowledgement_required THEN 'APPLY_BELOW_FLOOR' ELSE 'APPLY' END
    FROM public.budget_plan_proposals WHERE id = p_proposal
$$;

-- The user message the client sends when the apply chip is tapped.
CREATE FUNCTION pg_temp.tap(p_user uuid, p_proposal uuid) RETURNS bigint LANGUAGE plpgsql AS $$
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
  VALUES (v_session, 'user', 'Trả lời:' || chr(10) || '1. Áp dụng (mã đề xuất '
          || p_proposal || '/' || pg_temp.option_of(p_proposal) || ')')
  RETURNING id INTO v_id;
  RETURN v_id;
END;
$$;

CREATE FUNCTION pg_temp.confirm_sql(p_proposal uuid, p_message bigint, p_key uuid)
RETURNS text LANGUAGE sql AS $$
  SELECT format('SELECT public.confirm_goal_plan_proposal(%L, %L, %s, %L)',
                p_proposal, pg_temp.option_of(p_proposal), p_message, p_key)
$$;

CREATE FUNCTION pg_temp.rename_sql(p_goal bigint) RETURNS text LANGUAGE sql AS $$
  SELECT format('WITH c AS (UPDATE public.saving_goals SET name = %L WHERE id = %s RETURNING id) '
                'SELECT to_jsonb(count(*)) FROM c', 'Đà Lạt mùa hoa', p_goal)
$$;

CREATE FUNCTION pg_temp.delete_sql(p_goal bigint) RETURNS text LANGUAGE sql AS $$
  SELECT format('WITH c AS (DELETE FROM public.saving_goals WHERE id = %s RETURNING id) '
                'SELECT to_jsonb(count(*)) FROM c', p_goal)
$$;

CREATE FUNCTION pg_temp.code(p_result text) RETURNS text LANGUAGE sql AS $$
  SELECT split_part(p_result, ' ', 1)
$$;

CREATE FUNCTION pg_temp.goal_plans(p_user uuid) RETURNS bigint LANGUAGE sql AS $$
  SELECT count(*) FROM public.budget_plans WHERE user_id = p_user AND config_version = 'goal-plan-v1'
$$;

-- ---------------------------------------------------------------------------
-- Racing sessions, as in proposal_races_test.sql
-- ---------------------------------------------------------------------------
CREATE FUNCTION pg_temp.open(p_name text) RETURNS int LANGUAGE plpgsql AS $$
BEGIN
  PERFORM goal_race_dblink.dblink_connect(p_name,
    format('host=127.0.0.1 dbname=%s user=%s', current_database(), current_user));
  PERFORM goal_race_dblink.dblink_exec(p_name, 'SET statement_timeout = ''60s''');
  PERFORM goal_race_dblink.dblink_exec(p_name, $def$
    CREATE FUNCTION pg_temp.race(p_user uuid, p_sql text) RETURNS text LANGUAGE plpgsql AS $f$
    DECLARE
      v_out jsonb;
    BEGIN
      PERFORM set_config('request.jwt.claims',
        json_build_object('sub', p_user, 'role', 'authenticated')::text, true);
      SET LOCAL ROLE authenticated;
      EXECUTE p_sql INTO v_out;
      RETURN 'OK ' || v_out::text;
    EXCEPTION WHEN OTHERS THEN
      RETURN SQLSTATE || ' ' || SQLERRM;
    END;
    $f$ $def$);
  RETURN (SELECT pid FROM goal_race_dblink.dblink(p_name, 'SELECT pg_backend_pid()') AS t(pid int));
END;
$$;

CREATE FUNCTION pg_temp.result(p_name text) RETURNS text LANGUAGE plpgsql AS $$
DECLARE
  v_result text;
BEGIN
  SELECT r INTO v_result FROM goal_race_dblink.dblink_get_result(p_name) AS t(r text);
  PERFORM 1 FROM goal_race_dblink.dblink_get_result(p_name) AS t(r text);
  RETURN v_result;
END;
$$;

CREATE FUNCTION pg_temp.wait_blocked(p_name text, p_pid int, p_by int) RETURNS void
LANGUAGE plpgsql AS $$
BEGIN
  FOR i IN 1 .. 3000 LOOP
    IF (p_by IS NULL AND cardinality(pg_blocking_pids(p_pid)) > 0)
       OR p_by = ANY (pg_blocking_pids(p_pid)) THEN
      RETURN;
    END IF;
    IF goal_race_dblink.dblink_is_busy(p_name) = 0 THEN
      RAISE EXCEPTION 'Racer % finished before it waited for the gate: %',
        p_name, pg_temp.result(p_name);
    END IF;
    PERFORM pg_sleep(0.01);
  END LOOP;
  RAISE EXCEPTION 'Racer % never waited for a lock within 30 seconds', p_name;
END;
$$;

CREATE FUNCTION pg_temp.race(
  p_gate text, p_a_user uuid, p_a_sql text, p_b_user uuid, p_b_sql text
) RETURNS text[] LANGUAGE plpgsql AS $$
DECLARE
  v_gate int := pg_temp.open('gate');
  v_a int := pg_temp.open('a');
  v_b int := pg_temp.open('b');
  v_results text[];
BEGIN
  PERFORM goal_race_dblink.dblink_exec('gate', 'BEGIN');
  PERFORM pg_temp.check(
    (SELECT count(*) FROM goal_race_dblink.dblink('gate', p_gate) AS t(x int)) = 1,
    'the gate locks one row: ' || p_gate);
  PERFORM goal_race_dblink.dblink_send_query('a', format('SELECT pg_temp.race(%L, %L)', p_a_user, p_a_sql));
  PERFORM pg_temp.wait_blocked('a', v_a, v_gate);
  PERFORM goal_race_dblink.dblink_send_query('b', format('SELECT pg_temp.race(%L, %L)', p_b_user, p_b_sql));
  PERFORM pg_temp.wait_blocked('b', v_b, NULL);
  PERFORM goal_race_dblink.dblink_exec('gate', 'COMMIT');
  v_results := ARRAY[pg_temp.result('a'), pg_temp.result('b')];
  PERFORM goal_race_dblink.dblink_disconnect('gate');
  PERFORM goal_race_dblink.dblink_disconnect('a');
  PERFORM goal_race_dblink.dblink_disconnect('b');
  RETURN v_results;
END;
$$;

CREATE FUNCTION pg_temp.goal_gate(p_goal bigint) RETURNS text LANGUAGE sql AS $$
  SELECT format('SELECT 1 FROM public.saving_goals WHERE id = %s FOR UPDATE', p_goal)
$$;

-- ---------------------------------------------------------------------------
-- An existing goal is locked before the claim
-- ---------------------------------------------------------------------------
-- A user edit or delete holds the goal row as the gate does. A confirmation
-- that did not lock the goal would not wait for the gate, and the race would
-- fail; one that locked it after the claim would read a stale goal.
DO $$
DECLARE
  v_first text;
  v_edit text;
  u uuid;
  v_plan bigint;
  v_goal bigint;
  p uuid;
  m bigint;
  v_edit_sql text;
  v text[];
BEGIN
  FOREACH v_edit IN ARRAY ARRAY['rename', 'delete'] LOOP
    FOREACH v_first IN ARRAY ARRAY['confirm', 'edit'] LOOP
      PERFORM pg_temp.start_case();
      COMMIT;
      u := gen_random_uuid();
      v_plan := pg_temp.setup(u);
      v_goal := pg_temp.goal(u);
      p := pg_temp.propose(u, v_plan, v_goal);
      m := pg_temp.tap(u, p);
      v_edit_sql := CASE v_edit WHEN 'rename' THEN pg_temp.rename_sql(v_goal)
                                ELSE pg_temp.delete_sql(v_goal) END;
      COMMIT;

      IF v_first = 'confirm' THEN
        v := pg_temp.race(pg_temp.goal_gate(v_goal),
          u, pg_temp.confirm_sql(p, m, gen_random_uuid()), u, v_edit_sql);
        PERFORM pg_temp.check(pg_temp.code(v[1]) = 'OK',
          'the confirm queued first applies (' || v_edit || '): ' || v[1]);
        PERFORM pg_temp.check(v[2] = 'OK 1',
          'the ' || v_edit || ' after it goes through: ' || v[2]);
        PERFORM pg_temp.check(pg_temp.goal_plans(u) = 1
          AND (SELECT status FROM public.budget_plan_proposals WHERE id = p) = 'APPLIED',
          'one goal plan (' || v_edit || ')');
        IF v_edit = 'rename' THEN
          PERFORM pg_temp.check(EXISTS (
            SELECT 1 FROM public.budget_plans
             WHERE user_id = u AND goal_id = v_goal AND title = 'Mục tiêu: Đà Lạt'),
            'the plan was made from the goal the user reviewed');
        ELSE
          PERFORM pg_temp.check(EXISTS (
            SELECT 1 FROM public.budget_plans
             WHERE user_id = u AND config_version = 'goal-plan-v1' AND goal_id IS NULL),
            'the goal plan forgets the goal deleted after it');
        END IF;
      ELSE
        v := pg_temp.race(pg_temp.goal_gate(v_goal),
          u, v_edit_sql, u, pg_temp.confirm_sql(p, m, gen_random_uuid()));
        PERFORM pg_temp.check(v[1] = 'OK 1', 'the ' || v_edit || ' queued first goes through: ' || v[1]);
        PERFORM pg_temp.check(v[2] LIKE 'PT409 Mục tiêu đã thay đổi%',
          'the confirm after the ' || v_edit || ' sees it: ' || v[2]);
        PERFORM pg_temp.check(pg_temp.goal_plans(u) = 0
          AND (SELECT status FROM public.budget_plan_proposals WHERE id = p) = 'ACTIVE',
          'nothing is applied after the ' || v_edit);
      END IF;
    END LOOP;
  END LOOP;

  RAISE NOTICE 'Goal plan races: existing goal lock checks passed';
END;
$$;

-- ---------------------------------------------------------------------------
-- A new goal goes straight to the claim
-- ---------------------------------------------------------------------------
-- Two taps under two keys: the claim's plan lock orders them, the first
-- creates the goal and the plan, the second meets an applied proposal.
DO $$
DECLARE
  u uuid := gen_random_uuid();
  v_plan bigint;
  p uuid;
  v text[];
BEGIN
  PERFORM pg_temp.start_case();
  COMMIT;
  v_plan := pg_temp.setup(u);
  p := pg_temp.propose(u, v_plan, NULL);
  v := ARRAY[pg_temp.confirm_sql(p, pg_temp.tap(u, p), gen_random_uuid()),
             pg_temp.confirm_sql(p, pg_temp.tap(u, p), gen_random_uuid())];
  COMMIT;
  v := pg_temp.race(format('SELECT 1 FROM public.budget_plans WHERE id = %s FOR UPDATE', v_plan),
    u, v[1], u, v[2]);
  PERFORM pg_temp.check(pg_temp.code(v[1]) = 'OK', 'the first tap applies: ' || v[1]);
  PERFORM pg_temp.check(v[2] LIKE 'PT409 Đề xuất đã được áp dụng.%',
    'the second key meets an applied proposal: ' || v[2]);
  PERFORM pg_temp.check(pg_temp.goal_plans(u) = 1
    AND (SELECT count(*) FROM public.saving_goals WHERE user_id = u) = 1
    AND (SELECT count(*) FROM public.budget_plan_events WHERE user_id = u) = 1,
    'one goal, one plan and one event');

  RAISE NOTICE 'Goal plan races: new goal checks passed';
END;
$$;

-- ---------------------------------------------------------------------------
-- Cleanup: the users and everything they own, then dblink
-- ---------------------------------------------------------------------------
DELETE FROM auth.users WHERE id IN (SELECT id FROM race_users);
DO $$
BEGIN
  PERFORM pg_temp.check(NOT EXISTS (SELECT 1 FROM public.budget_plans WHERE user_id IN (SELECT id FROM race_users))
    AND NOT EXISTS (SELECT 1 FROM public.saving_goals WHERE user_id IN (SELECT id FROM race_users))
    AND NOT EXISTS (SELECT 1 FROM public.transactions WHERE user_id IN (SELECT id FROM race_users))
    AND NOT EXISTS (SELECT 1 FROM public.budget_plan_proposals WHERE user_id IN (SELECT id FROM race_users))
    AND NOT EXISTS (SELECT 1 FROM public.budget_plan_events WHERE user_id IN (SELECT id FROM race_users))
    AND NOT EXISTS (SELECT 1 FROM public.finance_revisions WHERE user_id IN (SELECT id FROM race_users))
    AND NOT EXISTS (SELECT 1 FROM public.accounts WHERE user_id IN (SELECT id FROM race_users))
    AND NOT EXISTS (SELECT 1 FROM public.ai_chat_sessions WHERE user_id IN (SELECT id FROM race_users)),
    'the race users left no rows behind');
END;
$$;
DROP EXTENSION dblink;
DROP SCHEMA goal_race_dblink;
DO $$
BEGIN
  PERFORM pg_temp.check(NOT EXISTS (SELECT 1 FROM pg_extension WHERE extname = 'dblink')
    AND NOT EXISTS (SELECT 1 FROM pg_namespace WHERE nspname = 'goal_race_dblink'),
    'dblink is gone');
  RAISE NOTICE 'Goal plan races: cleanup passed';
END;
$$;
