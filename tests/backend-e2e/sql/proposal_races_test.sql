-- Proposals under real concurrency (ADR 0013, 0015): two sessions racing on
-- one proposal, plan or key. Runs as the migrating superuser after every
-- migration, like the other files here, with two differences:
--
-- * A racer is a second session opened with dblink, which sees committed
--   rows only, so each case commits its data. Every case uses fresh users,
--   recorded in race_users and deleted at the end with everything they own.
-- * dblink lives in its own schema for the length of this file and is
--   dropped at the end, so the catalog checks of the other files see the
--   database without it.
--
-- How a race is made to overlap without relying on timing: a third session,
-- the gate, locks the row the RPCs contend for. Racer A is sent and the file
-- waits until A is blocked by the gate; racer B is sent and the file waits
-- until B is blocked too. Only then does the gate commit. Both calls are
-- then in flight at once, and PostgreSQL grants a row lock to its waiters in
-- queue order, so A always goes first: each case expects one exact outcome.
-- A wait is a polled lock condition with a 30 second limit, never a sleep
-- that decides the result.

DROP SCHEMA IF EXISTS race_dblink CASCADE;
CREATE SCHEMA race_dblink;
CREATE EXTENSION dblink WITH SCHEMA race_dblink;
CREATE TEMP TABLE race_users (id uuid PRIMARY KEY);

CREATE FUNCTION pg_temp.check(p_ok boolean, p_label text) RETURNS void LANGUAGE plpgsql AS $$
BEGIN
  IF p_ok IS NOT TRUE THEN
    RAISE EXCEPTION 'Proposal race check failed: %', p_label;
  END IF;
END;
$$;

CREATE FUNCTION pg_temp.today() RETURNS date LANGUAGE sql AS $$
  SELECT (now() AT TIME ZONE 'Asia/Ho_Chi_Minh')::date
$$;

-- A case previews and confirms on one Vietnam day. Each race is bounded by
-- its two 30 second waits and the racers' 60 second statement timeout, and a
-- case runs at most three, so a case starts only with ten minutes of the day
-- left, and otherwise after midnight. The caller commits right after, so
-- now(), which the RPCs read the day from, is taken after the wait.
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

-- The README example of confirm_budget_plan_proposal_test.sql: day 5 of a
-- 30-day plan, 400,000 spent, groups food 60,000 / transport 15,000 /
-- lifestyle 25,000 a day. Returns the plan id.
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

-- An apply option as the engine cuts it, and the cancel option.
CREATE FUNCTION pg_temp.options(
  p_food text, p_transport text, p_after text, p_unallocated text
) RETURNS jsonb LANGUAGE sql AS $$
  SELECT jsonb_build_array(
    jsonb_build_object(
      'option_id', 'APPLY', 'action', 'APPLY', 'label', 'Đã mua',
      'floor_acknowledgement_required', false,
      'allocations', jsonb_build_array(
        jsonb_build_object('group_key', 'food', 'pillar', 'needs', 'daily_amount', p_food),
        jsonb_build_object('group_key', 'lifestyle', 'pillar', 'wants', 'daily_amount', '0.00'),
        jsonb_build_object('group_key', 'transport', 'pillar', 'needs', 'daily_amount', p_transport)),
      'daily_allowance_after', p_after,
      'unallocated_amount', p_unallocated),
    jsonb_build_object(
      'option_id', 'CANCEL', 'action', 'CANCEL', 'label', 'Hoãn lại',
      'floor_acknowledgement_required', false, 'allocations', '[]'::jsonb,
      'daily_allowance_after', NULL, 'unallocated_amount', NULL))
$$;

-- The engine's cut of a 1,500,000 purchase on the example's day 5.
CREATE FUNCTION pg_temp.example() RETURNS jsonb LANGUAGE sql AS $$
  SELECT pg_temp.options('33846.15', '8461.54', '42307.69', '0.06')
$$;

-- The call that stores a purchase proposal, as SQL a racer can run. The
-- revision is read when the call is built.
CREATE FUNCTION pg_temp.create_sql(
  p_user uuid, p_plan bigint, p_version int, p_amount numeric, p_options jsonb,
  p_key uuid, p_fingerprint text
) RETURNS text LANGUAGE sql AS $$
  SELECT format(
    'SELECT to_jsonb(public.create_budget_plan_proposal(%L, %s, %s, %s, %L, %s, %L, %L, %L, '
    'false, %L, %L, %s, NULL, %L, %L, NULL))',
    'PURCHASE', p_plan, p_version,
    (SELECT revision FROM public.finance_revisions WHERE user_id = p_user),
    pg_temp.today(), p_amount, p_options, repeat('a', 64), 'rebalance-proposal-v1',
    p_key, p_fingerprint, pg_temp.wallet(p_user), 'lifestyle', 'Tai nghe')
$$;

CREATE FUNCTION pg_temp.confirm_sql(p_proposal uuid, p_message bigint, p_key uuid)
RETURNS text LANGUAGE sql AS $$
  SELECT format('SELECT public.confirm_budget_plan_proposal(%L, %L, %s, %L)',
                p_proposal, 'APPLY', p_message, p_key)
$$;

CREATE FUNCTION pg_temp.cancel_sql(p_proposal uuid) RETURNS text LANGUAGE sql AS $$
  SELECT format('SELECT to_jsonb(public.cancel_budget_plan_proposal(%L))', p_proposal)
$$;

-- Runs p_sql as the user in this session, as PostgREST would; returns
-- 'OK <json>' or '<SQLSTATE> <message>'. A refused call writes nothing.
CREATE FUNCTION pg_temp.run_as(p_user uuid, p_sql text) RETURNS text LANGUAGE plpgsql AS $$
DECLARE
  v_out jsonb;
BEGIN
  PERFORM pg_temp.as_user(p_user);
  SET LOCAL ROLE authenticated;
  EXECUTE p_sql INTO v_out;
  RESET ROLE;
  RETURN 'OK ' || v_out::text;
EXCEPTION WHEN OTHERS THEN
  RETURN SQLSTATE || ' ' || SQLERRM;
END;
$$;

CREATE FUNCTION pg_temp.propose(
  p_user uuid, p_plan bigint, p_version int, p_amount numeric, p_options jsonb
) RETURNS uuid LANGUAGE plpgsql AS $$
DECLARE
  v_out text := pg_temp.run_as(p_user, pg_temp.create_sql(p_user, p_plan, p_version,
    p_amount, p_options, gen_random_uuid(), repeat('f', 64)));
BEGIN
  PERFORM pg_temp.check(v_out LIKE 'OK %', 'the proposal is stored: ' || v_out);
  RETURN (substr(v_out, 4)::jsonb ->> 'id')::uuid;
END;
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
  VALUES (v_session, 'user',
          'Trả lời:' || chr(10) || '1. Đã mua (mã đề xuất ' || p_proposal || '/APPLY)')
  RETURNING id INTO v_id;
  RETURN v_id;
END;
$$;

CREATE FUNCTION pg_temp.code(p_result text) RETURNS text LANGUAGE sql AS $$
  SELECT split_part(p_result, ' ', 1)
$$;

CREATE FUNCTION pg_temp.purchases(p_user uuid, p_amount numeric DEFAULT 1500000)
RETURNS bigint LANGUAGE sql AS $$
  SELECT count(*) FROM public.transactions WHERE user_id = p_user AND amount = p_amount
$$;

CREATE FUNCTION pg_temp.events(p_user uuid) RETURNS bigint LANGUAGE sql AS $$
  SELECT count(*) FROM public.budget_plan_events WHERE user_id = p_user
$$;

CREATE FUNCTION pg_temp.status(p_proposal uuid) RETURNS text LANGUAGE sql AS $$
  SELECT status FROM public.budget_plan_proposals WHERE id = p_proposal
$$;

CREATE FUNCTION pg_temp.version(p_plan bigint) RETURNS int LANGUAGE sql AS $$
  SELECT plan_version FROM public.budget_plans WHERE id = p_plan
$$;

-- ---------------------------------------------------------------------------
-- Racing sessions
-- ---------------------------------------------------------------------------

-- Opens a session to this database that can run calls as a user; returns
-- its backend pid. 127.0.0.1 is trusted inside the database container, so
-- no password is passed.
CREATE FUNCTION pg_temp.open(p_name text) RETURNS int LANGUAGE plpgsql AS $$
BEGIN
  PERFORM race_dblink.dblink_connect(p_name,
    format('host=127.0.0.1 dbname=%s user=%s', current_database(), current_user));
  -- A racer stuck past this fails the file instead of hanging it.
  PERFORM race_dblink.dblink_exec(p_name, 'SET statement_timeout = ''60s''');
  PERFORM race_dblink.dblink_exec(p_name, $def$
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
  RETURN (SELECT pid FROM race_dblink.dblink(p_name, 'SELECT pg_backend_pid()') AS t(pid int));
END;
$$;

-- The one row a racer's call returned.
CREATE FUNCTION pg_temp.result(p_name text) RETURNS text LANGUAGE plpgsql AS $$
DECLARE
  v_result text;
BEGIN
  SELECT r INTO v_result FROM race_dblink.dblink_get_result(p_name) AS t(r text);
  -- dblink needs one more call, returning nothing, before the next query.
  PERFORM 1 FROM race_dblink.dblink_get_result(p_name) AS t(r text);
  RETURN v_result;
END;
$$;

-- Waits until the racer is blocked on a lock, by p_by when given.
CREATE FUNCTION pg_temp.wait_blocked(p_name text, p_pid int, p_by int) RETURNS void
LANGUAGE plpgsql AS $$
BEGIN
  FOR i IN 1 .. 3000 LOOP
    IF (p_by IS NULL AND cardinality(pg_blocking_pids(p_pid)) > 0)
       OR p_by = ANY (pg_blocking_pids(p_pid)) THEN
      RETURN;
    END IF;
    IF race_dblink.dblink_is_busy(p_name) = 0 THEN
      RAISE EXCEPTION 'Racer % finished before it waited for the gate: %',
        p_name, pg_temp.result(p_name);
    END IF;
    PERFORM pg_sleep(0.01);
  END LOOP;
  RAISE EXCEPTION 'Racer % never waited for a lock within 30 seconds', p_name;
END;
$$;

-- Holds the row p_gate locks, starts A, then B, each once the one before is
-- blocked, releases the gate and returns both results, A first.
CREATE FUNCTION pg_temp.race(
  p_gate text, p_a_user uuid, p_a_sql text, p_b_user uuid, p_b_sql text
) RETURNS text[] LANGUAGE plpgsql AS $$
DECLARE
  v_gate int := pg_temp.open('gate');
  v_a int := pg_temp.open('a');
  v_b int := pg_temp.open('b');
  v_results text[];
BEGIN
  PERFORM race_dblink.dblink_exec('gate', 'BEGIN');
  PERFORM pg_temp.check(
    (SELECT count(*) FROM race_dblink.dblink('gate', p_gate) AS t(x int)) = 1,
    'the gate locks one row: ' || p_gate);
  PERFORM race_dblink.dblink_send_query('a', format('SELECT pg_temp.race(%L, %L)', p_a_user, p_a_sql));
  PERFORM pg_temp.wait_blocked('a', v_a, v_gate);
  PERFORM race_dblink.dblink_send_query('b', format('SELECT pg_temp.race(%L, %L)', p_b_user, p_b_sql));
  PERFORM pg_temp.wait_blocked('b', v_b, NULL);
  PERFORM race_dblink.dblink_exec('gate', 'COMMIT');
  v_results := ARRAY[pg_temp.result('a'), pg_temp.result('b')];
  PERFORM race_dblink.dblink_disconnect('gate');
  PERFORM race_dblink.dblink_disconnect('a');
  PERFORM race_dblink.dblink_disconnect('b');
  RETURN v_results;
END;
$$;

-- The wallet row: every confirmation locks it in the claim, and the
-- purchase it writes locks it again in the balance trigger.
CREATE FUNCTION pg_temp.wallet_gate(p_user uuid) RETURNS text LANGUAGE sql AS $$
  SELECT format('SELECT 1 FROM public.accounts WHERE id = %s FOR UPDATE', pg_temp.wallet(p_user))
$$;

-- ---------------------------------------------------------------------------
-- Two purchases on one snapshot
-- ---------------------------------------------------------------------------
DO $$
DECLARE
  u constant uuid := gen_random_uuid();
  v_plan bigint;
  p1 uuid;
  p2 uuid;
  p3 uuid;
  m1 bigint;
  m2 bigint;
  v text[];
  v_next text;
BEGIN
  PERFORM pg_temp.start_case();
  COMMIT;
  v_plan := pg_temp.setup(u);
  p1 :=pg_temp.propose(u, v_plan, 1, 1500000, pg_temp.example());
  p2 := pg_temp.propose(u, v_plan, 1, 1500000, pg_temp.example());
  PERFORM pg_temp.check((SELECT count(DISTINCT source_revision) FROM public.budget_plan_proposals
                          WHERE id IN (p1, p2)) = 1, 'both proposals read the same snapshot');
  m1 := pg_temp.tap(u, p1);
  m2 := pg_temp.tap(u, p2);
  COMMIT;

  v := pg_temp.race(pg_temp.wallet_gate(u),
    u, pg_temp.confirm_sql(p1, m1, gen_random_uuid()),
    u, pg_temp.confirm_sql(p2, m2, gen_random_uuid()));
  PERFORM pg_temp.check(pg_temp.code(v[1]) = 'OK', 'the first confirm applies: ' || v[1]);
  PERFORM pg_temp.check(pg_temp.code(v[2]) = 'PT409',
    'the competing confirm on the same snapshot is a conflict: ' || v[2]);
  PERFORM pg_temp.check(pg_temp.purchases(u) = 1 AND pg_temp.events(u) = 1
    AND pg_temp.version(v_plan) = 2, 'one purchase, one event, one new plan version');
  PERFORM pg_temp.check(pg_temp.status(p1) = 'APPLIED' AND pg_temp.status(p2) = 'ACTIVE',
    'the loser is left as it was previewed');

  -- The next purchase is previewed on the balance after the first commit:
  -- R = 3,000,000 - 400,000 - 1,500,000; the engine cuts 200,000 from the
  -- first cut to these figures. A cut on the old balance would not match.
  p3 := pg_temp.propose(u, v_plan, 2, 200000,
    pg_temp.options('27692.30', '6923.08', '34615.38', '0.12'));
  v_next := pg_temp.run_as(u, pg_temp.confirm_sql(p3, pg_temp.tap(u, p3), gen_random_uuid()));
  PERFORM pg_temp.check(pg_temp.code(v_next) = 'OK'
    AND (substr(v_next, 4)::jsonb ->> 'daily_allowance_after')::numeric = 34615.38,
    'the next purchase applies on the balance after the first: ' || v_next);
  PERFORM pg_temp.check(pg_temp.purchases(u, 200000) = 1 AND pg_temp.version(v_plan) = 3,
    'the next purchase is written once');

  RAISE NOTICE 'Proposal races: competing confirms checks passed';
END;
$$;

-- ---------------------------------------------------------------------------
-- A cancel racing a confirmation, in both orders
-- ---------------------------------------------------------------------------
-- The gate is the proposal row: the cancel locks only that row, and the
-- claim locks it last, after the plan, the wallet and the revision.
DO $$
DECLARE
  v_first text;
  u uuid;
  v_plan bigint;
  p uuid;
  m bigint;
  v_revision bigint;
  v text[];
BEGIN
  FOREACH v_first IN ARRAY ARRAY['confirm', 'cancel'] LOOP
    PERFORM pg_temp.start_case();
    COMMIT;
    u := gen_random_uuid();
    v_plan := pg_temp.setup(u);
    p := pg_temp.propose(u, v_plan, 1, 1500000, pg_temp.example());
    m := pg_temp.tap(u, p);
    v_revision := (SELECT revision FROM public.finance_revisions WHERE user_id = u);
    COMMIT;

    IF v_first = 'confirm' THEN
      v := pg_temp.race(format('SELECT 1 FROM public.budget_plan_proposals WHERE id = %L FOR UPDATE', p),
        u, pg_temp.confirm_sql(p, m, gen_random_uuid()), u, pg_temp.cancel_sql(p));
      PERFORM pg_temp.check(pg_temp.code(v[1]) = 'OK', 'the confirm queued first applies: ' || v[1]);
      PERFORM pg_temp.check(pg_temp.code(v[2]) = 'PT409',
        'a cancel after the confirm is a conflict: ' || v[2]);
      PERFORM pg_temp.check(pg_temp.status(p) = 'APPLIED' AND pg_temp.purchases(u) = 1
        AND pg_temp.events(u) = 1 AND pg_temp.version(v_plan) = 2,
        'the proposal is applied once');
    ELSE
      v := pg_temp.race(format('SELECT 1 FROM public.budget_plan_proposals WHERE id = %L FOR UPDATE', p),
        u, pg_temp.cancel_sql(p), u, pg_temp.confirm_sql(p, m, gen_random_uuid()));
      PERFORM pg_temp.check(pg_temp.code(v[1]) = 'OK'
        AND substr(v[1], 4)::jsonb ->> 'status' = 'CANCELLED', 'the cancel queued first wins: ' || v[1]);
      PERFORM pg_temp.check(pg_temp.code(v[2]) = 'PT409',
        'a confirm after the cancel is a conflict: ' || v[2]);
      PERFORM pg_temp.check(pg_temp.status(p) = 'CANCELLED' AND pg_temp.purchases(u) = 0
        AND pg_temp.events(u) = 0 AND pg_temp.version(v_plan) = 1
        AND (SELECT revision FROM public.finance_revisions WHERE user_id = u) = v_revision,
        'a cancelled proposal writes no finance data');
    END IF;
  END LOOP;

  RAISE NOTICE 'Proposal races: cancel against confirm checks passed';
END;
$$;

-- ---------------------------------------------------------------------------
-- One key, twice at once
-- ---------------------------------------------------------------------------
DO $$
DECLARE
  u uuid := gen_random_uuid();
  v_plan bigint;
  p uuid;
  k uuid := gen_random_uuid();
  v text[];
BEGIN
  -- A double tap: the same chip, the same key, two messages, both in flight.
  PERFORM pg_temp.start_case();
  COMMIT;
  v_plan := pg_temp.setup(u);
  p :=pg_temp.propose(u, v_plan, 1, 1500000, pg_temp.example());
  v := ARRAY[pg_temp.confirm_sql(p, pg_temp.tap(u, p), k),
             pg_temp.confirm_sql(p, pg_temp.tap(u, p), k)];
  COMMIT;
  v := pg_temp.race(pg_temp.wallet_gate(u), u, v[1], u, v[2]);
  PERFORM pg_temp.check(pg_temp.code(v[1]) = 'OK', 'the first tap applies: ' || v[1]);
  PERFORM pg_temp.check(v[2] = v[1], 'the second tap returns the same receipt: ' || v[2]);
  PERFORM pg_temp.check(pg_temp.purchases(u) = 1 AND pg_temp.events(u) = 1
    AND pg_temp.version(v_plan) = 2, 'a double tap writes once');

  -- Two requests storing a proposal under one key: the second meets the
  -- first through ON CONFLICT DO NOTHING (ADR 0013), not through its
  -- lookup, because the first had not committed when it looked. The gate
  -- is the revision row both lock before inserting.
  PERFORM pg_temp.start_case();
  COMMIT;
  u := gen_random_uuid();
  v_plan := pg_temp.setup(u);
  k := gen_random_uuid();
  v := ARRAY[pg_temp.create_sql(u, v_plan, 1, 1500000, pg_temp.example(), k, repeat('1', 64)),
             pg_temp.create_sql(u, v_plan, 1, 1500000, pg_temp.example(), k, repeat('2', 64))];
  COMMIT;
  v := pg_temp.race(format('SELECT 1 FROM public.finance_revisions WHERE user_id = %L FOR UPDATE', u),
    u, v[1], u, v[2]);
  PERFORM pg_temp.check(pg_temp.code(v[1]) = 'OK', 'the first request stores: ' || v[1]);
  PERFORM pg_temp.check(pg_temp.code(v[2]) = 'PT409',
    'the same key with another request is refused: ' || v[2]);
  PERFORM pg_temp.check((SELECT count(*) FROM public.budget_plan_proposals
      WHERE user_id = u AND idempotency_key = k AND request_fingerprint = repeat('1', 64)) = 1
    AND (SELECT count(*) FROM public.budget_plan_proposals WHERE user_id = u) = 1,
    'one proposal, the first request''s');

  k := gen_random_uuid();
  v := ARRAY[pg_temp.create_sql(u, v_plan, 1, 1500000, pg_temp.example(), k, repeat('3', 64)),
             pg_temp.create_sql(u, v_plan, 1, 1500000, pg_temp.example(), k, repeat('3', 64))];
  COMMIT;
  v := pg_temp.race(format('SELECT 1 FROM public.finance_revisions WHERE user_id = %L FOR UPDATE', u),
    u, v[1], u, v[2]);
  PERFORM pg_temp.check(pg_temp.code(v[1]) = 'OK' AND v[2] = v[1],
    'the same request under one key returns the stored proposal: ' || v[1] || ' / ' || v[2]);
  PERFORM pg_temp.check((SELECT count(*) FROM public.budget_plan_proposals
      WHERE user_id = u AND idempotency_key = k) = 1, 'the repeated request stores nothing more');

  RAISE NOTICE 'Proposal races: one key checks passed';
END;
$$;

-- ---------------------------------------------------------------------------
-- Cleanup: the users and everything they own, then dblink
-- ---------------------------------------------------------------------------
DELETE FROM auth.users WHERE id IN (SELECT id FROM race_users);
DO $$
BEGIN
  PERFORM pg_temp.check(NOT EXISTS (SELECT 1 FROM public.budget_plans WHERE user_id IN (SELECT id FROM race_users))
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
DROP SCHEMA race_dblink;
DO $$
BEGIN
  PERFORM pg_temp.check(NOT EXISTS (SELECT 1 FROM pg_extension WHERE extname = 'dblink')
    AND NOT EXISTS (SELECT 1 FROM pg_namespace WHERE nspname = 'race_dblink'),
    'dblink is gone');
  RAISE NOTICE 'Proposal races: cleanup passed';
END;
$$;
