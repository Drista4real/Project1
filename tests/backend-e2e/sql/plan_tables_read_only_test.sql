-- ADR 0017: budget_plans, daily_allocations and budget_plan_events are
-- read-only to clients (202612060003). A plan is written only by the
-- SECURITY DEFINER functions that check their caller: create_budget_plan,
-- expire_overdue_budget_plans and confirm_budget_plan_proposal, which
-- confirm_budget_plan_proposal_test.sql proves still applies a proposal.
-- Runs as the migrating superuser in a transaction that is rolled back.
BEGIN;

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

-- The SQLSTATE of one statement run as p_role for p_user, or OK. A statement
-- that succeeds is rolled back too, so one leak cannot hide the next check.
CREATE FUNCTION pg_temp.attempt(p_user uuid, p_role text, p_sql text) RETURNS text
LANGUAGE plpgsql AS $$
BEGIN
  PERFORM pg_temp.as_role(p_user, p_role);
  EXECUTE p_sql;
  RAISE EXCEPTION USING ERRCODE = 'P0001', MESSAGE = 'attempt succeeded';
EXCEPTION WHEN OTHERS THEN
  IF SQLERRM = 'attempt succeeded' THEN
    RETURN 'OK';
  END IF;
  RETURN SQLSTATE;
END;
$$;

-- The rows of a query as p_role for p_user.
CREATE FUNCTION pg_temp.visible(p_user uuid, p_role text, p_sql text) RETURNS bigint
LANGUAGE plpgsql AS $$
DECLARE
  v_count bigint;
BEGIN
  PERFORM pg_temp.as_role(p_user, p_role);
  EXECUTE 'SELECT count(*) FROM (' || p_sql || ') q' INTO v_count;
  RESET ROLE;
  RETURN v_count;
END;
$$;

DO $$
DECLARE
  v_tables constant regclass[] := ARRAY[
    'public.budget_plans', 'public.daily_allocations', 'public.budget_plan_events'
  ]::regclass[];
  v_failures text[] := '{}';
  v_table regclass;
  v_role text;
  v_privilege text;
  v_sql text;
  v_code text;
  u1 uuid := pg_temp.new_user();
  u2 uuid := pg_temp.new_user();
  v_plan bigint;
  v_wallet bigint;
  v_marked bigint;
  v_count bigint;
BEGIN
  -- Catalog: no write privilege, at table or column level, for any client.
  FOREACH v_table IN ARRAY v_tables LOOP
    FOREACH v_role IN ARRAY ARRAY['anon', 'authenticated'] LOOP
      FOREACH v_privilege IN ARRAY ARRAY[
        'INSERT', 'UPDATE', 'DELETE', 'TRUNCATE', 'REFERENCES', 'TRIGGER', 'MAINTAIN'
      ] LOOP
        IF has_table_privilege(v_role, v_table, v_privilege) THEN
          v_failures := v_failures || (v_role || ' has ' || v_privilege || ' on ' || v_table::text);
        END IF;
      END LOOP;
      FOREACH v_privilege IN ARRAY ARRAY['INSERT', 'UPDATE', 'REFERENCES'] LOOP
        IF has_any_column_privilege(v_role, v_table, v_privilege) THEN
          v_failures := v_failures || (v_role || ' has column ' || v_privilege || ' on ' || v_table::text);
        END IF;
      END LOOP;
    END LOOP;
    IF EXISTS (SELECT 1 FROM pg_class c, aclexplode(c.relacl) a
                WHERE c.oid = v_table AND a.grantee = 0) THEN
      v_failures := v_failures || ('PUBLIC has a privilege on ' || v_table::text);
    END IF;
    IF NOT has_table_privilege('authenticated', v_table, 'SELECT') THEN
      v_failures := v_failures || ('authenticated cannot SELECT ' || v_table::text);
    END IF;
    IF has_table_privilege('anon', v_table, 'SELECT') THEN
      v_failures := v_failures || ('anon can SELECT ' || v_table::text);
    END IF;
    -- The server-only role is not a client path and keeps its grants.
    IF NOT has_table_privilege('service_role', v_table, 'INSERT') THEN
      v_failures := v_failures || ('service_role lost INSERT on ' || v_table::text);
    END IF;
    IF NOT (SELECT relrowsecurity FROM pg_class WHERE oid = v_table) THEN
      v_failures := v_failures || ('RLS is off on ' || v_table::text);
    END IF;
    IF EXISTS (SELECT 1 FROM pg_policy WHERE polrelid = v_table
                AND (polcmd <> 'r' OR polroles <> ARRAY['authenticated'::regrole::oid])) THEN
      v_failures := v_failures || ('a policy other than SELECT for authenticated on ' || v_table::text);
    END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_policy WHERE polrelid = v_table) THEN
      v_failures := v_failures || ('no SELECT policy on ' || v_table::text);
    END IF;
  END LOOP;

  -- A plan through the function, as its owner.
  PERFORM pg_temp.as_role(u1, 'authenticated');
  v_plan := (public.create_budget_plan('Kế hoạch', 1000000, 30, 0, 0, NULL, 60, 15, 25,
    (now() AT TIME ZONE 'Asia/Ho_Chi_Minh')::date, NULL)).id;
  RESET ROLE;
  IF (SELECT count(*) FROM public.daily_allocations WHERE plan_id = v_plan) <> 90 THEN
    v_failures := v_failures || 'create_budget_plan did not write the plan'::text;
  END IF;
  INSERT INTO public.budget_plan_events (plan_id, user_id, event_type, proposal, accepted)
  VALUES (v_plan, u1, 'CREATED', '[]', '[]');

  -- Every direct write is refused by the grant, for the owner and for anon.
  FOREACH v_role IN ARRAY ARRAY['authenticated', 'anon'] LOOP
    FOREACH v_sql IN ARRAY ARRAY[
      format('INSERT INTO public.budget_plans (user_id, total_income, duration_days, start_date, '
             'spendable_budget, daily_allowance) VALUES (%L, 1, 1, current_date, 1, 1)', u1),
      format('UPDATE public.budget_plans SET plan_version = 99, status = %L WHERE id = %s',
             'REBALANCED', v_plan),
      format('UPDATE public.budget_plans SET daily_allowance = 1 WHERE id = %s', v_plan),
      format('DELETE FROM public.budget_plans WHERE id = %s', v_plan),
      format('INSERT INTO public.daily_allocations (plan_id, day_index, alloc_date, group_key, '
             'pillar, amount) VALUES (%s, 31, current_date, %L, %L, 9999999)',
             v_plan, 'food', 'needs'),
      format('UPDATE public.daily_allocations SET amount = 9999999 WHERE plan_id = %s', v_plan),
      format('UPDATE public.daily_allocations SET actual_spent = 0 WHERE plan_id = %s', v_plan),
      format('DELETE FROM public.daily_allocations WHERE plan_id = %s AND day_index = 30', v_plan),
      format('INSERT INTO public.budget_plan_events (plan_id, user_id, event_type, proposal, '
             'accepted) VALUES (%s, %L, %L, %L, %L)', v_plan, u1, 'REBALANCED', '[]', '[]'),
      format('UPDATE public.budget_plan_events SET event_type = %L WHERE plan_id = %s',
             'CANCELLED', v_plan),
      format('DELETE FROM public.budget_plan_events WHERE plan_id = %s', v_plan),
      'TRUNCATE public.daily_allocations',
      'TRUNCATE public.budget_plans CASCADE'
    ] LOOP
      v_code := pg_temp.attempt(u1, v_role, v_sql);
      IF v_code <> '42501' THEN
        v_failures := v_failures || (v_role || ' got ' || v_code || ' for: ' || v_sql);
      END IF;
    END LOOP;
  END LOOP;

  -- Nothing changed.
  IF (SELECT row(status, plan_version, daily_allowance)::text FROM public.budget_plans WHERE id = v_plan)
     <> row('ACTIVE', 1, 33333.33::numeric(15, 2))::text THEN
    v_failures := v_failures || 'a refused write changed the plan'::text;
  END IF;
  IF (SELECT count(*) FROM public.daily_allocations WHERE plan_id = v_plan AND amount < 9999999) <> 90 THEN
    v_failures := v_failures || 'a refused write changed an allocation'::text;
  END IF;

  -- The owner reads their own rows, another user none, anon nothing at all.
  FOREACH v_sql IN ARRAY ARRAY[
    format('SELECT 1 FROM public.budget_plans WHERE id = %s', v_plan),
    format('SELECT 1 FROM public.daily_allocations WHERE plan_id = %s', v_plan),
    format('SELECT 1 FROM public.budget_plan_events WHERE plan_id = %s', v_plan)
  ] LOOP
    IF pg_temp.visible(u1, 'authenticated', v_sql) = 0 THEN
      v_failures := v_failures || ('the owner cannot read: ' || v_sql);
    END IF;
    IF pg_temp.visible(u2, 'authenticated', v_sql) <> 0 THEN
      v_failures := v_failures || ('another user reads: ' || v_sql);
    END IF;
    v_code := pg_temp.attempt(u1, 'anon', v_sql);
    IF v_code <> '42501' THEN
      v_failures := v_failures || ('anon got ' || v_code || ' reading: ' || v_sql);
    END IF;
  END LOOP;

  -- Another user cannot expire the owner's plan through the function.
  UPDATE public.budget_plans SET start_date = start_date - 60 WHERE id = v_plan;
  PERFORM pg_temp.as_role(u2, 'authenticated');
  PERFORM public.expire_overdue_budget_plans();
  RESET ROLE;
  IF (SELECT status FROM public.budget_plans WHERE id = v_plan) <> 'ACTIVE' THEN
    v_failures := v_failures || 'another user expired the plan'::text;
  END IF;
  PERFORM pg_temp.as_role(u1, 'authenticated');
  PERFORM public.expire_overdue_budget_plans();
  RESET ROLE;
  IF (SELECT status FROM public.budget_plans WHERE id = v_plan) <> 'EXPIRED' THEN
    v_failures := v_failures || 'the owner''s overdue plan did not expire'::text;
  END IF;

  -- Deleting a plan, which only the database itself can do now, clears the
  -- fixed expense marker of the owner's transactions (202611280002).
  v_wallet := (SELECT id FROM public.accounts WHERE user_id = u1 ORDER BY id LIMIT 1);
  PERFORM pg_temp.as_role(u1, 'authenticated');
  INSERT INTO public.transactions (user_id, account_id, amount, transaction_type,
    fixed_expense_plan_id)
  VALUES (u1, v_wallet, 2500000, 'expense', v_plan) RETURNING id INTO v_marked;
  RESET ROLE;
  DELETE FROM public.budget_plans WHERE id = v_plan;
  SELECT count(*) INTO v_count FROM public.transactions
   WHERE id = v_marked AND fixed_expense_plan_id IS NULL AND amount = 2500000;
  IF v_count <> 1 THEN
    v_failures := v_failures || 'deleting the plan did not clear the marker'::text;
  END IF;

  IF cardinality(v_failures) > 0 THEN
    RAISE EXCEPTION 'plan tables read-only checks failed:%',
      E'\n  - ' || array_to_string(v_failures, E'\n  - ');
  END IF;
  RAISE NOTICE 'budget_plans, daily_allocations and budget_plan_events are read-only to clients';
END;
$$;

ROLLBACK;
