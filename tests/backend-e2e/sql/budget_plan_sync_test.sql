-- B15/B16: catalog checks for the budget plan engine. Read-only; raises once
-- with every failure so one run shows the whole picture.
--
-- A fresh stack applies every migration, so this passes from the start. It
-- guards against a later migration bringing back a 40001 raise in the
-- functions that apply a proposal, or dropping the array checks; drift on the
-- live database is caught by backend/scripts/check_function_drift.py instead.
-- rebalance_plan, which these checks used to read, is closed to every client
-- (ADR 0016); rebalance_plan_closed_test.sql checks that.
DO $$
DECLARE
  v_failures text[] := '{}';
  v_name text;
  v_fn regprocedure;
  v_body text;
  v_check text;
BEGIN
  -- to_regprocedure returns NULL instead of raising, so a missing function is
  -- one failure and the CHECK constraints are still inspected.
  FOREACH v_name IN ARRAY ARRAY[
    'public.claim_budget_plan_proposal(uuid, text, uuid, text)',
    'public.confirm_budget_plan_proposal(uuid, text, bigint, uuid)'
  ] LOOP
    v_fn := to_regprocedure(v_name);
    IF v_fn IS NULL THEN
      v_failures := v_failures || ('missing function ' || v_name);
      CONTINUE;
    END IF;
    SELECT prosrc INTO v_body FROM pg_proc WHERE oid = v_fn;
    -- The bodies also say "not 40001" in a comment, so match the quoted code.
    IF position('''PT409''' IN v_body) = 0 THEN
      v_failures := v_failures || (v_name || ' does not raise PT409');
    END IF;
    IF position('''40001''' IN v_body) > 0 THEN
      v_failures := v_failures || (v_name || ' raises 40001');
    END IF;
  END LOOP;

  FOREACH v_check IN ARRAY ARRAY[
    'budget_plan_events_proposal_array',
    'budget_plan_events_accepted_array'
  ] LOOP
    IF NOT EXISTS (
      SELECT 1 FROM pg_constraint
       WHERE conrelid = to_regclass('public.budget_plan_events')
         AND contype = 'c'
         AND conname = v_check
    ) THEN
      v_failures := v_failures || ('missing CHECK ' || v_check);
    END IF;
  END LOOP;

  IF cardinality(v_failures) > 0 THEN
    RAISE EXCEPTION 'budget plan catalog checks failed:%', E'\n  - ' || array_to_string(v_failures, E'\n  - ');
  END IF;
END;
$$;
