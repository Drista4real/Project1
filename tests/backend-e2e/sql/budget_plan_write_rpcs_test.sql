-- create_budget_plan and expire_overdue_budget_plans (202612060002, ADR 0017).
-- Runs as the migrating superuser after every migration, in a transaction
-- that is rolled back; each call runs as a signed-in user.
--
-- The expected figures are the Python engine's (compute_plan_totals and the
-- per-day split it replaced) for the same inputs: half-up rounding, a last
-- day that takes the remainder, odd ratios, very large and very small sums.
-- BudgetPlanIT compares more inputs against /preview over HTTP.
BEGIN;

CREATE FUNCTION pg_temp.check(p_ok boolean, p_label text) RETURNS void LANGUAGE plpgsql AS $$
BEGIN
  IF p_ok IS NOT TRUE THEN
    RAISE EXCEPTION 'Budget plan write RPC check failed: %', p_label;
  END IF;
END;
$$;

CREATE FUNCTION pg_temp.today() RETURNS date LANGUAGE sql AS $$
  SELECT (now() AT TIME ZONE 'Asia/Ho_Chi_Minh')::date
$$;

CREATE FUNCTION pg_temp.new_user() RETURNS uuid LANGUAGE plpgsql AS $$
DECLARE
  v_user uuid := gen_random_uuid();
BEGIN
  INSERT INTO auth.users (id, email, aud, role)
  VALUES (v_user, v_user::text || '@example.com', 'authenticated', 'authenticated');
  RETURN v_user;
END;
$$;

CREATE FUNCTION pg_temp.as_role(p_user uuid, p_role text) RETURNS void LANGUAGE plpgsql AS $$
BEGIN
  PERFORM set_config('request.jwt.claims',
    json_build_object('sub', p_user, 'role', p_role)::text, true);
  EXECUTE format('SET LOCAL ROLE %I', p_role);
END;
$$;

-- Creates a plan as p_user and returns its id.
CREATE FUNCTION pg_temp.create(
  p_user uuid, p_income numeric, p_fixed numeric, p_savings numeric, p_days int,
  p_food int, p_transport int, p_lifestyle int,
  p_floor numeric DEFAULT NULL, p_key uuid DEFAULT NULL, p_start date DEFAULT '2026-11-01'
) RETURNS bigint LANGUAGE plpgsql AS $$
DECLARE
  v_plan public.budget_plans;
BEGIN
  PERFORM pg_temp.as_role(p_user, 'authenticated');
  v_plan := public.create_budget_plan('Kế hoạch', p_income, p_days, p_savings, p_fixed,
    p_floor, p_food, p_transport, p_lifestyle, p_start, p_key);
  RESET ROLE;
  RETURN v_plan.id;
END;
$$;

-- The SQLSTATE a call raises as p_role, or OK.
CREATE FUNCTION pg_temp.create_error(
  p_role text, p_title text, p_income numeric, p_days int, p_food int,
  p_fixed numeric DEFAULT 0, p_floor numeric DEFAULT NULL, p_user uuid DEFAULT NULL,
  p_start date DEFAULT '2026-11-01'
) RETURNS text LANGUAGE plpgsql AS $$
BEGIN
  PERFORM pg_temp.as_role(COALESCE(p_user, gen_random_uuid()), p_role);
  PERFORM public.create_budget_plan(p_title, p_income, p_days, 0, p_fixed, p_floor,
    p_food, 15, 85 - p_food, p_start, NULL);
  RESET ROLE;
  RETURN 'OK';
EXCEPTION WHEN OTHERS THEN
  RETURN SQLSTATE;
END;
$$;

-- Each group: its total, the amount of days 1 to n - 1, and the last day.
CREATE FUNCTION pg_temp.expect(
  p_plan bigint, p_label text, p_spendable numeric, p_allowance numeric, p_floor numeric,
  p_groups jsonb
) RETURNS void LANGUAGE plpgsql AS $$
DECLARE
  v_plan public.budget_plans;
  v_group text;
  v_pillar text;
  v_rows int;
  v_sum numeric;
  v_first numeric;
  v_last numeric;
  v_start date;
  v_end date;
  v_other int;
BEGIN
  SELECT * INTO v_plan FROM public.budget_plans WHERE id = p_plan;
  PERFORM pg_temp.check(v_plan.status = 'ACTIVE' AND v_plan.plan_version = 1
    AND v_plan.config_version = 'budget-engine-v1', p_label || ': a new plan is active at version 1');
  PERFORM pg_temp.check(v_plan.spendable_budget = p_spendable, p_label || ': spendable budget');
  PERFORM pg_temp.check(v_plan.daily_allowance = p_allowance, p_label || ': daily allowance');
  PERFORM pg_temp.check(v_plan.survival_floor = p_floor, p_label || ': survival floor');
  SELECT count(*) INTO v_rows FROM public.daily_allocations WHERE plan_id = p_plan;
  PERFORM pg_temp.check(v_rows = 3 * v_plan.duration_days, p_label || ': one row per group and day');
  FOR v_group, v_pillar IN
    SELECT * FROM (VALUES ('food', 'needs'), ('transport', 'needs'), ('lifestyle', 'wants')) g
  LOOP
    SELECT count(*), sum(amount), min(alloc_date), max(alloc_date),
           count(*) FILTER (WHERE pillar <> v_pillar
                               OR alloc_date <> v_plan.start_date + day_index - 1),
           max(amount) FILTER (WHERE day_index = 1),
           max(amount) FILTER (WHERE day_index = v_plan.duration_days)
      INTO v_rows, v_sum, v_start, v_end, v_other, v_first, v_last
      FROM public.daily_allocations WHERE plan_id = p_plan AND group_key = v_group;
    PERFORM pg_temp.check(v_rows = v_plan.duration_days AND v_other = 0
      AND v_start = v_plan.start_date
      AND v_end = v_plan.start_date + v_plan.duration_days - 1,
      p_label || ': ' || v_group || ' covers every day with its pillar');
    PERFORM pg_temp.check(v_sum = (p_groups -> v_group ->> 0)::numeric,
      p_label || ': ' || v_group || ' days sum back to its total');
    PERFORM pg_temp.check(v_plan.duration_days = 1 OR v_first = (p_groups -> v_group ->> 1)::numeric,
      p_label || ': ' || v_group || ' daily amount');
    PERFORM pg_temp.check(v_last = (p_groups -> v_group ->> 2)::numeric,
      p_label || ': ' || v_group || ' last day takes the remainder');
    SELECT count(*) INTO v_other FROM public.daily_allocations
     WHERE plan_id = p_plan AND group_key = v_group
       AND day_index < v_plan.duration_days AND amount <> v_first;
    PERFORM pg_temp.check(v_other = 0, p_label || ': ' || v_group || ' days before the last are equal');
  END LOOP;
END;
$$;

DO $$
DECLARE
  u1 uuid := pg_temp.new_user();
  u2 uuid := pg_temp.new_user();
  v_key uuid := gen_random_uuid();
  v_plan bigint;
  v_again bigint;
  v_count int;
  v_running bigint;
  v_today_end bigint;
  v_cancelled bigint;
  v_foreign bigint;
BEGIN
  -- The figures of the Python engine for the same inputs.
  PERFORM pg_temp.expect(pg_temp.create(u1, 1000000, 0, 0, 30, 60, 15, 25),
    'default split', 1000000, 33333.33, 0,
    '{"food": [600000, 20000, 20000], "transport": [150000, 5000, 5000],
      "lifestyle": [250000, 8333.33, 8333.43]}');
  PERFORM pg_temp.expect(pg_temp.create(u1, 1000.10, 0, 0, 4, 60, 15, 25),
    'half-up rounding', 1000.10, 250.03, 0,
    '{"food": [600.06, 150.02, 150.00], "transport": [150.02, 37.51, 37.49],
      "lifestyle": [250.02, 62.51, 62.49]}');
  PERFORM pg_temp.expect(pg_temp.create(u1, 1000000, 0, 0, 7, 33, 33, 34),
    'odd ratios', 1000000, 142857.14, 0,
    '{"food": [330000, 47142.86, 47142.84], "transport": [330000, 47142.86, 47142.84],
      "lifestyle": [340000, 48571.43, 48571.42]}');
  PERFORM pg_temp.expect(pg_temp.create(u1, 9999999999999.99, 123456789.01, 0.01, 365, 37, 41, 22),
    'largest amount', 9999876543210.97, 27396922036.19, 338237.78,
    '{"food": [3699954320988.06, 10136861153.39, 10136861154.10],
      "transport": [4099949382716.50, 11232738034.84, 11232738034.74],
      "lifestyle": [2199972839506.41, 6027322847.96, 6027322848.97]}');
  PERFORM pg_temp.expect(pg_temp.create(u1, 10, 0, 0, 3, 50, 25, 25),
    'small amount', 10, 3.33, 0,
    '{"food": [5.00, 1.67, 1.66], "transport": [2.50, 0.83, 0.84],
      "lifestyle": [2.50, 0.83, 0.84]}');
  PERFORM pg_temp.expect(pg_temp.create(u1, 8000000, 3000000, 2000000, 30, 60, 15, 25, 12345.67),
    'floor override', 3000000, 100000, 12345.67,
    '{"food": [1800000, 60000, 60000], "transport": [450000, 15000, 15000],
      "lifestyle": [750000, 25000, 25000]}');
  PERFORM pg_temp.expect(pg_temp.create(u1, 500, 0, 0, 1, 60, 15, 25),
    'one day', 500, 500, 0,
    '{"food": [300, 300, 300], "transport": [75, 75, 75], "lifestyle": [125, 125, 125]}');

  -- The owner is the caller, never a parameter.
  v_plan := pg_temp.create(u2, 1000000, 0, 0, 30, 60, 15, 25, NULL, v_key);
  PERFORM pg_temp.check((SELECT user_id FROM public.budget_plans WHERE id = v_plan) = u2,
    'the plan belongs to the caller');

  -- A repeated key returns the stored plan and writes nothing.
  v_again := pg_temp.create(u2, 5000000, 0, 0, 10, 60, 15, 25, NULL, v_key);
  PERFORM pg_temp.check(v_again = v_plan, 'a repeated key returns the stored plan');
  PERFORM pg_temp.check((SELECT count(*) FROM public.daily_allocations WHERE plan_id = v_plan) = 90,
    'a repeated key adds no allocation');
  -- The same key belongs to each user on their own.
  PERFORM pg_temp.check(pg_temp.create(u1, 1000000, 0, 0, 30, 60, 15, 25, NULL, v_key) <> v_plan,
    'another user may use the same key');

  -- Anon is refused by the grant; a token without a user by the body.
  PERFORM pg_temp.check(pg_temp.create_error('anon', 'x', 1000, 30, 60) = '42501',
    'anon cannot create a plan');
  PERFORM pg_temp.check(NOT has_function_privilege('anon',
    'public.create_budget_plan(text, numeric, int, numeric, numeric, numeric, int, int, int, date, uuid)',
    'EXECUTE'), 'anon has no EXECUTE on create_budget_plan');
  PERFORM set_config('request.jwt.claims', '{"role": "authenticated"}', true);
  BEGIN
    SET LOCAL ROLE authenticated;
    PERFORM public.create_budget_plan('x', 1000, 30, 0, 0, NULL, 60, 15, 25, '2026-11-01', NULL);
    RESET ROLE;
    PERFORM pg_temp.check(false, 'a token without a user creates a plan');
  EXCEPTION WHEN insufficient_privilege THEN
    RESET ROLE;
  END;

  -- The API's bounds hold for a direct call too.
  PERFORM pg_temp.check(pg_temp.create_error('authenticated', '', 1000, 30, 60) = '22023', 'empty title');
  PERFORM pg_temp.check(pg_temp.create_error('authenticated', repeat('x', 121), 1000, 30, 60) = '22023',
    'title over 120 characters');
  PERFORM pg_temp.check(pg_temp.create_error('authenticated', 'x', 1000, 0, 60) = '22023', 'zero days');
  PERFORM pg_temp.check(pg_temp.create_error('authenticated', 'x', 1000, 366, 60) = '22023', '366 days');
  PERFORM pg_temp.check(pg_temp.create_error('authenticated', 'x', -1, 30, 60) = '22023', 'negative income');
  PERFORM pg_temp.check(pg_temp.create_error('authenticated', 'x', 1000.001, 30, 60) = '22023',
    'a fraction of a cent');
  PERFORM pg_temp.check(pg_temp.create_error('authenticated', 'x', 10000000000000, 30, 60) = '22023',
    'an amount the column cannot hold');
  PERFORM pg_temp.check(pg_temp.create_error('authenticated', 'x', 1000, 30, 60, 0, -5) = '22023',
    'a negative floor override');
  PERFORM pg_temp.check(pg_temp.create_error('authenticated', 'x', 1000, 30, 90) = '22023',
    'ratios that do not add up to 100');
  PERFORM pg_temp.check(pg_temp.create_error('authenticated', 'x', 1000, 30, 60, 1000) = '22023',
    'nothing left to spend');
  PERFORM pg_temp.check(pg_temp.create_error('authenticated', 'x', 1000, 30, 60, 0, NULL, u1) = 'OK',
    'valid inputs are accepted');
  -- Every day of a plan, with the day of margin each read adds around it, is
  -- a date the API can read (years 1 to 9999).
  PERFORM pg_temp.check(pg_temp.create_error('authenticated', 'x', 1000, 1, 60, 0, NULL, NULL,
    '9999-12-30') = '22023', 'a last day after 9999-12-29');
  PERFORM pg_temp.check(pg_temp.create_error('authenticated', 'x', 1000, 2, 60, 0, NULL, NULL,
    '9999-12-29') = '22023', 'a two-day plan from 9999-12-29');
  PERFORM pg_temp.check(pg_temp.create_error('authenticated', 'x', 1000, 1, 60, 0, NULL, u1,
    '9999-12-29') = 'OK', 'a one-day plan on 9999-12-29');
  PERFORM pg_temp.check(pg_temp.create_error('authenticated', 'x', 1000, 1, 60, 0, NULL, NULL,
    '0001-01-01') = '22023', 'a start on 0001-01-01');
  PERFORM pg_temp.check(pg_temp.create_error('authenticated', 'x', 1000, 1, 60, 0, NULL, NULL,
    '0001-12-31 BC') = '22023', 'a start before year 1');
  PERFORM pg_temp.check(pg_temp.create_error('authenticated', 'x', 1000, 1, 60, 0, NULL, u1,
    '0001-01-02') = 'OK', 'a start on 0001-01-02');
  PERFORM pg_temp.check(pg_temp.create_error('authenticated', 'x', 1000, 1, 60, 0, NULL, NULL,
    'infinity') = '22023', 'an infinite start');
  PERFORM pg_temp.check(pg_temp.create_error('authenticated', 'x', 1000, 1, 60, 0, NULL, NULL,
    '5874897-12-31') = '22023', 'the last date PostgreSQL holds');

  -- Expiry: fixtures written as the migrating superuser.
  DELETE FROM public.budget_plans WHERE user_id IN (u1, u2);
  INSERT INTO public.budget_plans (user_id, status, total_income, duration_days, start_date,
    spendable_budget, daily_allowance)
  VALUES (u1, 'ACTIVE', 1, 5, pg_temp.today() - 10, 1, 1),
         (u1, 'REBALANCED', 1, 5, pg_temp.today() - 5, 1, 1);
  INSERT INTO public.budget_plans (user_id, status, total_income, duration_days, start_date,
    spendable_budget, daily_allowance)
  VALUES (u1, 'ACTIVE', 1, 5, pg_temp.today() - 4, 1, 1) RETURNING id INTO v_today_end;
  INSERT INTO public.budget_plans (user_id, status, total_income, duration_days, start_date,
    spendable_budget, daily_allowance)
  VALUES (u1, 'ACTIVE', 1, 5, pg_temp.today(), 1, 1) RETURNING id INTO v_running;
  INSERT INTO public.budget_plans (user_id, status, total_income, duration_days, start_date,
    spendable_budget, daily_allowance)
  VALUES (u1, 'CANCELLED', 1, 5, pg_temp.today() - 10, 1, 1) RETURNING id INTO v_cancelled;
  INSERT INTO public.budget_plans (user_id, status, total_income, duration_days, start_date,
    spendable_budget, daily_allowance)
  VALUES (u2, 'ACTIVE', 1, 5, pg_temp.today() - 10, 1, 1) RETURNING id INTO v_foreign;

  PERFORM pg_temp.as_role(u1, 'authenticated');
  v_count := public.expire_overdue_budget_plans();
  RESET ROLE;
  PERFORM pg_temp.check(v_count = 2, 'the two open plans past their last day expire');
  PERFORM pg_temp.check((SELECT count(*) FROM public.budget_plans
    WHERE user_id = u1 AND status = 'EXPIRED') = 2, 'both overdue plans are EXPIRED');
  PERFORM pg_temp.check((SELECT status FROM public.budget_plans WHERE id = v_today_end) = 'ACTIVE',
    'a plan on its last day stays open');
  PERFORM pg_temp.check((SELECT status FROM public.budget_plans WHERE id = v_running) = 'ACTIVE',
    'a running plan stays open');
  PERFORM pg_temp.check((SELECT status FROM public.budget_plans WHERE id = v_cancelled) = 'CANCELLED',
    'a closed plan keeps its status');
  PERFORM pg_temp.check((SELECT status FROM public.budget_plans WHERE id = v_foreign) = 'ACTIVE',
    'another user''s overdue plan is left alone');

  PERFORM pg_temp.as_role(u1, 'authenticated');
  v_count := public.expire_overdue_budget_plans();
  RESET ROLE;
  PERFORM pg_temp.check(v_count = 0, 'a second call expires nothing');

  PERFORM pg_temp.check(NOT has_function_privilege('anon',
    'public.expire_overdue_budget_plans()', 'EXECUTE'), 'anon has no EXECUTE on expiry');
  BEGIN
    PERFORM pg_temp.as_role(u2, 'anon');
    PERFORM public.expire_overdue_budget_plans();
    RESET ROLE;
    PERFORM pg_temp.check(false, 'anon expired plans');
  EXCEPTION WHEN insufficient_privilege THEN
    RESET ROLE;
  END;
  PERFORM pg_temp.check((SELECT status FROM public.budget_plans WHERE id = v_foreign) = 'ACTIVE',
    'anon expired nothing');

  RAISE NOTICE 'create_budget_plan and expire_overdue_budget_plans checks passed';
END;
$$;

ROLLBACK;
