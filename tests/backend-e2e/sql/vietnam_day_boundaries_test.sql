-- The Vietnam day and the proposal TTL (docs/large-purchase-rebalance,
-- section 6). Runs as the migrating superuser after every migration, in a
-- transaction that is rolled back, so the HTTP tests that follow start from
-- the same database.
--
-- The database clock cannot be moved, so the session time zone is: inside
-- the transaction, SET LOCAL TIME ZONE puts CURRENT_DATE on the Vietnam day
-- before, whatever the hour of the run, as the UTC of production does from
-- 00:00 to 06:59 in Vietnam. Every Vietnam day below is read from now(), the
-- clock the RPCs read the day and the TTL from.

-- The proposal and the claim must fall on one Vietnam day: with less than
-- two minutes of it left, wait past midnight before the transaction starts,
-- so now() is taken after the wait.
DO $$
DECLARE
  v_left interval := date_trunc('day', clock_timestamp() AT TIME ZONE 'Asia/Ho_Chi_Minh')
    + interval '1 day' - (clock_timestamp() AT TIME ZONE 'Asia/Ho_Chi_Minh');
BEGIN
  IF v_left < interval '2 minutes' THEN
    PERFORM pg_sleep(extract(epoch FROM v_left) + 2);
  END IF;
END;
$$;

BEGIN;

CREATE FUNCTION pg_temp.check(p_ok boolean, p_label text) RETURNS void LANGUAGE plpgsql AS $$
BEGIN
  IF p_ok IS NOT TRUE THEN
    RAISE EXCEPTION 'Vietnam day check failed: %', p_label;
  END IF;
END;
$$;

CREATE FUNCTION pg_temp.today() RETURNS date LANGUAGE sql AS $$
  SELECT (now() AT TIME ZONE 'Asia/Ho_Chi_Minh')::date
$$;

-- 00:00 of a Vietnam day, as a moment.
CREATE FUNCTION pg_temp.midnight(p_day date) RETURNS timestamptz LANGUAGE sql AS $$
  SELECT p_day::timestamp AT TIME ZONE 'Asia/Ho_Chi_Minh'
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

CREATE FUNCTION pg_temp.revision(p_user uuid) RETURNS bigint LANGUAGE sql AS $$
  SELECT revision FROM public.finance_revisions WHERE user_id = p_user
$$;

-- A user on day 5 of a 30-day plan with groups food 60,000 / lifestyle
-- 25,000 / transport 15,000 a day and nothing spent yet; the example of
-- docs/large-purchase-rebalance section 3 once 400,000 is spent.
CREATE FUNCTION pg_temp.setup(p_user uuid) RETURNS bigint LANGUAGE plpgsql AS $$
DECLARE
  v_plan bigint;
  v_start date := pg_temp.today() - 4;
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
  RETURN v_plan;
END;
$$;

CREATE FUNCTION pg_temp.spend(p_user uuid, p_amount numeric, p_at timestamptz)
RETURNS void LANGUAGE sql AS $$
  INSERT INTO public.transactions (user_id, account_id, amount, transaction_type, transaction_date)
  VALUES (p_user, pg_temp.wallet(p_user), p_amount, 'expense', p_at)
$$;

-- The options the backend stores for the example: 1,500,000 on day 5 after
-- 400,000 spent, cut by the Python engine.
CREATE FUNCTION pg_temp.options() RETURNS jsonb LANGUAGE sql AS $$
  SELECT jsonb_build_array(
    jsonb_build_object(
      'option_id', 'APPLY', 'action', 'APPLY', 'label', 'Đã mua',
      'floor_acknowledgement_required', false,
      'allocations', jsonb_build_array(
        jsonb_build_object('group_key', 'food', 'pillar', 'needs', 'daily_amount', '33846.15'),
        jsonb_build_object('group_key', 'lifestyle', 'pillar', 'wants', 'daily_amount', '0.00'),
        jsonb_build_object('group_key', 'transport', 'pillar', 'needs', 'daily_amount', '8461.54')),
      'daily_allowance_after', '42307.69',
      'unallocated_amount', '0.06'),
    jsonb_build_object(
      'option_id', 'CANCEL', 'action', 'CANCEL', 'label', 'Hoãn lại',
      'floor_acknowledgement_required', false, 'allocations', '[]'::jsonb,
      'daily_allowance_after', NULL, 'unallocated_amount', NULL))
$$;

-- Stores the example proposal as the user for p_day; the stored row.
CREATE FUNCTION pg_temp.propose(p_user uuid, p_plan bigint, p_day date)
RETURNS public.budget_plan_proposals LANGUAGE plpgsql AS $$
DECLARE
  v_row public.budget_plan_proposals;
BEGIN
  PERFORM pg_temp.as_user(p_user);
  SET LOCAL ROLE authenticated;
  SELECT * INTO v_row FROM public.create_budget_plan_proposal(
    'PURCHASE', p_plan, 1, pg_temp.revision(p_user), p_day, 1500000, pg_temp.options(),
    repeat('a', 64), 'rebalance-proposal-v1', false, gen_random_uuid(), repeat('f', 64),
    pg_temp.wallet(p_user), NULL, 'lifestyle', 'Tai nghe', NULL);
  RESET ROLE;
  RETURN v_row;
END;
$$;

-- The SQLSTATE and message of the same call, or OK. The subtransaction of
-- the handler also undoes the role switch.
CREATE FUNCTION pg_temp.propose_reason(p_user uuid, p_plan bigint, p_day date)
RETURNS text LANGUAGE plpgsql AS $$
BEGIN
  PERFORM pg_temp.propose(p_user, p_plan, p_day);
  RETURN 'OK';
EXCEPTION WHEN OTHERS THEN
  RETURN SQLSTATE || ' ' || SQLERRM;
END;
$$;

-- Repeats a stored request through create_budget_plan_proposal: same key,
-- same fingerprint. The status it returns, or SQLSTATE and message.
CREATE FUNCTION pg_temp.replay(p_user uuid, p_key uuid, p_fingerprint text)
RETURNS text LANGUAGE plpgsql AS $$
DECLARE
  v_row public.budget_plan_proposals;
BEGIN
  PERFORM pg_temp.as_user(p_user);
  SET LOCAL ROLE authenticated;
  SELECT * INTO v_row FROM public.create_budget_plan_proposal(
    'PURCHASE', 0, 1, 0, pg_temp.today(), 100, '[]'::jsonb, repeat('a', 64), 'test',
    false, p_key, p_fingerprint);
  RESET ROLE;
  RETURN v_row.status;
EXCEPTION WHEN OTHERS THEN
  RETURN SQLSTATE || ' ' || SQLERRM;
END;
$$;

CREATE FUNCTION pg_temp.cancel(p_user uuid, p_id uuid) RETURNS text LANGUAGE plpgsql AS $$
DECLARE
  v_status text;
BEGIN
  PERFORM pg_temp.as_user(p_user);
  SET LOCAL ROLE authenticated;
  SELECT status INTO v_status FROM public.cancel_budget_plan_proposal(p_id);
  RESET ROLE;
  RETURN v_status;
EXCEPTION WHEN OTHERS THEN
  RETURN SQLSTATE || ' ' || SQLERRM;
END;
$$;

-- An ACTIVE proposal written as the superuser, expiring at p_expires_at.
CREATE FUNCTION pg_temp.stored(
  p_user uuid, p_plan bigint, p_key uuid, p_fingerprint text, p_expires_at timestamptz
) RETURNS uuid LANGUAGE sql AS $$
  INSERT INTO public.budget_plan_proposals (
    user_id, plan_id, kind, plan_version, source_revision, local_date, amount,
    options, digest, algorithm_version, expires_at, idempotency_key,
    request_fingerprint, created_at)
  VALUES (p_user, p_plan, 'PURCHASE', 1, 0, pg_temp.today(), 100, '[]', repeat('a', 64),
    'test', p_expires_at, p_key, p_fingerprint, now() - interval '10 minutes')
  RETURNING id
$$;

-- The message the client sends when the user taps the APPLY chip.
CREATE FUNCTION pg_temp.tap(p_user uuid, p_proposal uuid) RETURNS bigint LANGUAGE plpgsql AS $$
DECLARE
  v_session bigint;
  v_id bigint;
BEGIN
  PERFORM pg_temp.as_user(p_user);
  INSERT INTO public.ai_chat_sessions (user_id) VALUES (p_user) RETURNING id INTO v_session;
  INSERT INTO public.ai_chat_messages (session_id, sender, content)
  VALUES (v_session, 'user',
    'Trả lời:' || chr(10) || '1. Đã mua (mã đề xuất ' || p_proposal || '/APPLY)')
  RETURNING id INTO v_id;
  RETURN v_id;
END;
$$;

-- Confirms the APPLY option as the user; the receipt, or SQLSTATE and
-- message under the key 'error'.
CREATE FUNCTION pg_temp.confirm(p_user uuid, p_proposal uuid) RETURNS jsonb
LANGUAGE plpgsql AS $$
DECLARE
  v_message bigint := pg_temp.tap(p_user, p_proposal);
  v_result jsonb;
BEGIN
  PERFORM pg_temp.as_user(p_user);
  SET LOCAL ROLE authenticated;
  v_result := public.confirm_budget_plan_proposal(p_proposal, 'APPLY', v_message,
    gen_random_uuid());
  RESET ROLE;
  RETURN v_result;
EXCEPTION WHEN OTHERS THEN
  RETURN jsonb_build_object('error', SQLSTATE || ' ' || SQLERRM);
END;
$$;

CREATE FUNCTION pg_temp.allocation(p_plan bigint, p_day date, p_group text, p_column text)
RETURNS numeric LANGUAGE sql AS $$
  SELECT CASE p_column WHEN 'amount' THEN amount ELSE actual_spent END
    FROM public.daily_allocations
   WHERE plan_id = p_plan AND alloc_date = p_day AND group_key = p_group
$$;

CREATE FUNCTION pg_temp.allocations(p_plan bigint) RETURNS text LANGUAGE sql AS $$
  SELECT string_agg(concat_ws(',', alloc_date, group_key, amount, actual_spent), ';' ORDER BY id)
    FROM public.daily_allocations WHERE plan_id = p_plan
$$;

-- ---------------------------------------------------------------------------
-- The database's CURRENT_DATE is another day than the Vietnam day
-- ---------------------------------------------------------------------------
-- UTC-17 is exactly a day behind Vietnam: CURRENT_DATE is the Vietnam day
-- before at any hour, as it is in UTC from 00:00 to 06:59 in Vietnam.
DO $$
BEGIN
  SET LOCAL TIME ZONE '<-17>+17';
  PERFORM pg_temp.check(
    (clock_timestamp() AT TIME ZONE 'Asia/Ho_Chi_Minh')::date = pg_temp.today(),
    'the run starts and stays on one Vietnam day');
  PERFORM pg_temp.check(CURRENT_DATE = pg_temp.today() - 1,
    'CURRENT_DATE is the Vietnam day before');
  RAISE NOTICE 'Session time zone %, CURRENT_DATE % and Vietnam day %',
    current_setting('TimeZone'), CURRENT_DATE, pg_temp.today();
END;
$$;

-- S1: a proposal is stored for the Vietnam day the database reads, never
-- for CURRENT_DATE nor for the day the caller sends.
DO $$
DECLARE
  u1 constant uuid := gen_random_uuid();
  v_plan bigint := pg_temp.setup(u1);
  v_row public.budget_plan_proposals;
BEGIN
  PERFORM pg_temp.spend(u1, 400000, pg_temp.midnight(pg_temp.today() - 3) + interval '12 hours');
  PERFORM pg_temp.check(
    pg_temp.propose_reason(u1, v_plan, CURRENT_DATE) LIKE 'PT409 Đã sang ngày mới%',
    'a proposal for CURRENT_DATE is refused as another day');
  PERFORM pg_temp.check(
    pg_temp.propose_reason(u1, v_plan, pg_temp.today() - 1) LIKE 'PT409 Đã sang ngày mới%',
    'a proposal for the Vietnam day before is refused');
  PERFORM pg_temp.check(
    pg_temp.propose_reason(u1, v_plan, pg_temp.today() + 1) LIKE 'PT409 Đã sang ngày mới%',
    'a proposal for the Vietnam day after is refused');
  v_row := pg_temp.propose(u1, v_plan, pg_temp.today());
  PERFORM pg_temp.check(v_row.status = 'ACTIVE' AND v_row.local_date = pg_temp.today(),
    'a proposal for the Vietnam day is stored on that day');
  PERFORM pg_temp.check(
    v_row.expires_at <= pg_temp.midnight(pg_temp.today() + 1)
    AND v_row.expires_at <= now() + interval '10 minutes' AND v_row.expires_at > now(),
    'the proposal expires within ten minutes and by the end of the Vietnam day');
  RAISE NOTICE 'S1 proposal day checks passed';
END;
$$;

-- S2: a proposal of another day is refused at confirmation as a new day,
-- even with time left on its TTL, and nothing is written.
DO $$
DECLARE
  u1 constant uuid := gen_random_uuid();
  v_plan bigint := pg_temp.setup(u1);
  v_id uuid;
  v_before text;
BEGIN
  PERFORM pg_temp.spend(u1, 400000, pg_temp.midnight(pg_temp.today() - 3) + interval '12 hours');
  v_id := (pg_temp.propose(u1, v_plan, pg_temp.today())).id;
  v_before := pg_temp.allocations(v_plan);
  UPDATE public.budget_plan_proposals
     SET local_date = pg_temp.today() - 1, expires_at = now() + interval '5 minutes'
   WHERE id = v_id;
  PERFORM pg_temp.check(
    pg_temp.confirm(u1, v_id) ->> 'error' LIKE 'PT409 Đã sang ngày mới%',
    'a proposal of the Vietnam day before is refused as a new day');
  UPDATE public.budget_plan_proposals SET local_date = pg_temp.today() + 1 WHERE id = v_id;
  PERFORM pg_temp.check(
    pg_temp.confirm(u1, v_id) ->> 'error' LIKE 'PT409 Đã sang ngày mới%',
    'a proposal of the Vietnam day after is refused as a new day');
  PERFORM pg_temp.check(pg_temp.allocations(v_plan) = v_before
    AND NOT EXISTS (SELECT 1 FROM public.transactions WHERE user_id = u1 AND amount = 1500000)
    AND (SELECT status FROM public.budget_plan_proposals WHERE id = v_id) = 'ACTIVE',
    'a refused new day writes nothing');
  RAISE NOTICE 'S2 new day checks passed';
END;
$$;

-- S3: confirming on the Vietnam day reads that day's groups, cuts from that
-- day on and books the spend on that day's row, whatever CURRENT_DATE says.
-- The day before holds another food amount, as an earlier rebalance leaves
-- it; the needs cut is shared by the current amounts, so a cut read from
-- that day differs from the stored one.
DO $$
DECLARE
  u1 constant uuid := gen_random_uuid();
  v_plan bigint := pg_temp.setup(u1);
  v_today constant date := pg_temp.today();
  v_receipt jsonb;
BEGIN
  UPDATE public.daily_allocations SET amount = 90000
   WHERE plan_id = v_plan AND alloc_date = v_today - 1 AND group_key = 'food';
  PERFORM pg_temp.spend(u1, 400000, pg_temp.midnight(v_today - 3) + interval '12 hours');
  v_receipt := pg_temp.confirm(u1, (pg_temp.propose(u1, v_plan, v_today)).id);
  PERFORM pg_temp.check(v_receipt ? 'transaction_id',
    'the proposal of the Vietnam day is applied: ' || coalesce(v_receipt ->> 'error', ''));
  PERFORM pg_temp.check(pg_temp.allocation(v_plan, v_today - 1, 'food', 'amount') = 90000
    AND pg_temp.allocation(v_plan, v_today - 1, 'lifestyle', 'amount') = 25000,
    'the day before the proposal keeps its allocation');
  PERFORM pg_temp.check(pg_temp.allocation(v_plan, v_today, 'food', 'amount') = 33846.15
    AND pg_temp.allocation(v_plan, v_today, 'lifestyle', 'amount') = 0
    AND pg_temp.allocation(v_plan, v_today + 1, 'food', 'amount') = 33846.15,
    'the cut starts on the proposal''s day');
  PERFORM pg_temp.check(pg_temp.allocation(v_plan, v_today, 'lifestyle', 'spent') = 1500000
    AND pg_temp.allocation(v_plan, v_today - 1, 'lifestyle', 'spent') = 0
    AND pg_temp.allocation(v_plan, v_today + 1, 'lifestyle', 'spent') = 0,
    'the spend is booked on the proposal''s day only');
  RAISE NOTICE 'S3 proposal day write checks passed';
END;
$$;

-- S4: E at confirmation runs from 00:00 of the start day in Vietnam. The
-- night before the plan, 23:30 (16:30Z) and its last microsecond, is not
-- spending; 00:00 on the start day (17:00Z the UTC day before) and 23:30 on
-- day 2 are. E is then 400,000, the only E the stored cut matches.
DO $$
DECLARE
  u1 constant uuid := gen_random_uuid();
  v_plan bigint := pg_temp.setup(u1);
  v_start constant date := pg_temp.today() - 4;
  v_receipt jsonb;
BEGIN
  PERFORM pg_temp.check(
    to_char((pg_temp.midnight(v_start) - interval '30 minutes') AT TIME ZONE 'UTC',
            'YYYY-MM-DD HH24:MI') = to_char(v_start - 1, 'YYYY-MM-DD') || ' 16:30'
    AND to_char(pg_temp.midnight(v_start) AT TIME ZONE 'UTC', 'YYYY-MM-DD HH24:MI')
      = to_char(v_start - 1, 'YYYY-MM-DD') || ' 17:00',
    'the fixtures sit at 16:30Z and 17:00Z of the UTC day before the start');
  PERFORM pg_temp.spend(u1, 1000000, pg_temp.midnight(v_start) - interval '30 minutes');
  PERFORM pg_temp.spend(u1, 1000000, pg_temp.midnight(v_start) - interval '1 microsecond');
  PERFORM pg_temp.spend(u1, 300000, pg_temp.midnight(v_start));
  PERFORM pg_temp.spend(u1, 100000, pg_temp.midnight(v_start + 1) + interval '23 hours 30 minutes');
  v_receipt := pg_temp.confirm(u1, (pg_temp.propose(u1, v_plan, pg_temp.today())).id);
  PERFORM pg_temp.check(
    (v_receipt ->> 'daily_allowance_after')::numeric = 42307.69
    AND (v_receipt -> 'after' ->> 'food')::numeric = 33846.15,
    'the confirmation reads E = 400,000 from 00:00 of the start day in Vietnam: '
      || coalesce(v_receipt ->> 'error', v_receipt::text));
  RAISE NOTICE 'S4 spending window checks passed';
END;
$$;

-- S5: a plan expires on the Vietnam day after its last day.
DO $$
DECLARE
  u1 constant uuid := gen_random_uuid();
  v_last_today bigint;
  v_last_yesterday bigint;
  v_count int;
BEGIN
  INSERT INTO auth.users (id, email, aud, role)
  VALUES (u1, u1::text || '@example.com', 'authenticated', 'authenticated');
  INSERT INTO public.budget_plans (user_id, status, total_income, duration_days, start_date,
    spendable_budget, daily_allowance)
  VALUES (u1, 'ACTIVE', 1, 5, pg_temp.today() - 4, 1, 1) RETURNING id INTO v_last_today;
  INSERT INTO public.budget_plans (user_id, status, total_income, duration_days, start_date,
    spendable_budget, daily_allowance)
  VALUES (u1, 'ACTIVE', 1, 5, pg_temp.today() - 5, 1, 1) RETURNING id INTO v_last_yesterday;
  PERFORM pg_temp.as_user(u1);
  SET LOCAL ROLE authenticated;
  v_count := public.expire_overdue_budget_plans();
  RESET ROLE;
  PERFORM pg_temp.check(v_count = 1
    AND (SELECT status FROM public.budget_plans WHERE id = v_last_yesterday) = 'EXPIRED',
    'a plan whose last day was the Vietnam day before expires');
  PERFORM pg_temp.check(
    (SELECT status FROM public.budget_plans WHERE id = v_last_today) = 'ACTIVE',
    'a plan on its last Vietnam day stays open');
  RAISE NOTICE 'S5 plan expiry checks passed';
END;
$$;

-- ---------------------------------------------------------------------------
-- The TTL ends at expires_at itself. now() is the start of this transaction,
-- the moment create and cancel compare with, so the bound is exact.
-- ---------------------------------------------------------------------------
-- S6: a repeated request meets an expiry at now() as expired; a microsecond
-- later the stored proposal is still returned.
DO $$
DECLARE
  u1 constant uuid := gen_random_uuid();
  v_plan bigint := pg_temp.setup(u1);
  k_at constant uuid := gen_random_uuid();
  k_after constant uuid := gen_random_uuid();
BEGIN
  PERFORM pg_temp.stored(u1, v_plan, k_at, repeat('1', 64), now());
  PERFORM pg_temp.stored(u1, v_plan, k_after, repeat('2', 64), now() + interval '1 microsecond');
  PERFORM pg_temp.check(
    pg_temp.replay(u1, k_at, repeat('1', 64)) LIKE 'PT409 Đề xuất đã hết hạn%',
    'a proposal expiring at now() is expired');
  PERFORM pg_temp.check(pg_temp.replay(u1, k_after, repeat('2', 64)) = 'ACTIVE',
    'a proposal expiring a microsecond after now() is returned');
  RAISE NOTICE 'S6 replay TTL bound checks passed';
END;
$$;

-- S7: cancelling at the expiry marks EXPIRED; a microsecond before, CANCELLED.
DO $$
DECLARE
  u1 constant uuid := gen_random_uuid();
  v_plan bigint := pg_temp.setup(u1);
BEGIN
  PERFORM pg_temp.check(
    pg_temp.cancel(u1, pg_temp.stored(u1, v_plan, gen_random_uuid(), repeat('3', 64), now()))
      = 'EXPIRED',
    'cancelling a proposal expiring at now() marks it EXPIRED');
  PERFORM pg_temp.check(
    pg_temp.cancel(u1, pg_temp.stored(u1, v_plan, gen_random_uuid(), repeat('4', 64),
      now() + interval '1 microsecond')) = 'CANCELLED',
    'cancelling a proposal expiring a microsecond after now() marks it CANCELLED');
  RAISE NOTICE 'S7 cancel TTL bound checks passed';
END;
$$;

ROLLBACK;
