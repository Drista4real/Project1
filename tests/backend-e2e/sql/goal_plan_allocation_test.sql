-- goal_plan_allocation (202612100001) against the shared goal plan cases.
-- Runs as the migrating superuser after every migration, in a transaction
-- that is rolled back.
--
-- The cases and their expected outputs are backend/tests/fixtures/
-- goal_plan_cases.json, mounted at /fixtures by compose.yaml. They were
-- computed independently of both the engine and this function (the file's
-- note says how); backend/tests/unit/test_goal_plan.py checks the Python
-- engine against the same file, so the two agree on every case.
\set cases `cat /fixtures/goal_plan_cases.json`

BEGIN;

CREATE TEMP TABLE goal_plan_cases ON COMMIT DROP AS
  SELECT c ->> 'name' AS name, c -> 'inputs' AS i, c -> 'expected' AS expected
    FROM pg_catalog.jsonb_array_elements((:'cases')::jsonb -> 'cases') AS c;

DO $$
DECLARE
  v_fn constant regprocedure := 'public.goal_plan_allocation(date, date, date,
    numeric, numeric, numeric, numeric, numeric, numeric, numeric, numeric,
    numeric, numeric, numeric, numeric)';
  v_failures text[] := '{}';
  v_case record;
  v_actual jsonb;
  v_count int := 0;
BEGIN
  FOR v_case IN SELECT * FROM goal_plan_cases ORDER BY name LOOP
    v_count := v_count + 1;
    v_actual := public.goal_plan_allocation(
      (v_case.i ->> 'today')::date,
      (v_case.i ->> 'current_plan_last_day')::date,
      (v_case.i ->> 'target_date')::date,
      (v_case.i ->> 'remaining_balance')::numeric,
      (v_case.i -> 'today_allocation' ->> 'food')::numeric,
      (v_case.i -> 'today_allocation' ->> 'transport')::numeric,
      (v_case.i -> 'today_allocation' ->> 'lifestyle')::numeric,
      (v_case.i ->> 'today_spent')::numeric,
      (v_case.i ->> 'fixed_expenses')::numeric,
      (v_case.i ->> 'marked_fixed')::numeric,
      (v_case.i ->> 'target_amount')::numeric,
      (v_case.i ->> 'current_amount')::numeric,
      COALESCE((v_case.i ->> 'saved_amount')::numeric, 0),
      COALESCE((v_case.i -> 'category_limits' ->> 'needs')::numeric, 0),
      COALESCE((v_case.i -> 'category_limits' ->> 'wants')::numeric, 0));
    IF v_actual IS DISTINCT FROM v_case.expected THEN
      v_failures := v_failures || pg_catalog.format(
        '%s: expected %s, got %s', v_case.name, v_case.expected, v_actual);
    END IF;
  END LOOP;
  -- A missing mount or an emptied file must not pass as "no mismatch".
  IF v_count < 20 THEN
    v_failures := v_failures || pg_catalog.format('only %s cases read', v_count);
  END IF;
  -- Only the confirming RPC, running as the owner, calls it.
  IF has_function_privilege('anon', v_fn, 'EXECUTE')
     OR has_function_privilege('authenticated', v_fn, 'EXECUTE') THEN
    v_failures := v_failures || 'a client role can execute goal_plan_allocation'::text;
  END IF;
  IF pg_catalog.cardinality(v_failures) > 0 THEN
    RAISE EXCEPTION E'Goal plan allocation check failed:\n%',
      pg_catalog.array_to_string(v_failures, E'\n');
  END IF;
  RAISE NOTICE 'goal_plan_allocation matched % shared cases', v_count;
END;
$$;

ROLLBACK;
