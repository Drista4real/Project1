-- ADR 0016: rebalance_plan is closed to every client role. It takes the cut,
-- the price and the wallet from its caller, so only the owner of the
-- function may run it; a purchase is applied through
-- confirm_budget_plan_proposal, which confirm_budget_plan_proposal_test.sql
-- proves still applies. Runs as the migrating superuser in a transaction
-- that is rolled back; every refused call stops at the grant, before the body.
BEGIN;

DO $$
DECLARE
  v_fn constant regprocedure :=
    'public.rebalance_plan(bigint, int, jsonb, jsonb, uuid)'::regprocedure;
  v_failures text[] := '{}';
  v_role text;
  v_message text;
BEGIN
  -- One function of that name in any schema, so PostgREST cannot reach
  -- another overload through /rest/v1/rpc/rebalance_plan.
  IF (SELECT count(*) FROM pg_proc WHERE proname = 'rebalance_plan') <> 1 THEN
    v_failures := v_failures || 'more than one function is named rebalance_plan'::text;
  END IF;

  -- A NULL ACL is the default one, which grants EXECUTE to PUBLIC.
  IF EXISTS (
    SELECT 1 FROM pg_proc p
     WHERE p.oid = v_fn
       AND (p.proacl IS NULL
            OR EXISTS (SELECT 1 FROM aclexplode(p.proacl) a WHERE a.grantee = 0))
  ) THEN
    v_failures := v_failures || ('PUBLIC can execute ' || v_fn::text);
  END IF;

  -- No role PostgREST can become (authenticator and every role it may switch
  -- to) may execute it, through a grant, PUBLIC or a membership. The owner and
  -- the admin roles of the SQL editor keep it; they are not a client path.
  FOR v_role IN
    SELECT r.rolname
      FROM pg_roles r
     WHERE pg_has_role('authenticator', r.oid, 'MEMBER')
       AND has_function_privilege(r.oid, v_fn, 'EXECUTE')
     ORDER BY 1
  LOOP
    v_failures := v_failures || (v_role || ' can execute ' || v_fn::text);
  END LOOP;

  -- The roles PostgREST switches to are refused by the grant itself.
  FOREACH v_role IN ARRAY ARRAY['anon', 'authenticated', 'service_role'] LOOP
    BEGIN
      PERFORM set_config('request.jwt.claims',
        json_build_object('sub', gen_random_uuid(), 'role', v_role)::text, true);
      EXECUTE format('SET LOCAL ROLE %I', v_role);
      PERFORM public.rebalance_plan(1, 1, '[]'::jsonb, '{}'::jsonb, gen_random_uuid());
      RESET ROLE;
      v_failures := v_failures || (v_role || ' called rebalance_plan');
    EXCEPTION WHEN insufficient_privilege THEN
      GET STACKED DIAGNOSTICS v_message = MESSAGE_TEXT;
      IF v_message NOT LIKE 'permission denied for function rebalance_plan%' THEN
        v_failures := v_failures || (v_role || ' was refused by the body: ' || v_message);
      END IF;
    WHEN OTHERS THEN
      v_failures := v_failures || (v_role || ' reached the body: ' || SQLERRM);
    END;
  END LOOP;

  IF cardinality(v_failures) > 0 THEN
    RAISE EXCEPTION 'rebalance_plan closed checks failed:%',
      E'\n  - ' || array_to_string(v_failures, E'\n  - ');
  END IF;
  RAISE NOTICE 'rebalance_plan is closed to every client role';
END;
$$;

ROLLBACK;
