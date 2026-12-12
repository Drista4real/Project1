-- Proposals and finance revisions (202611290001), with the goal columns of
-- 202612110001. Runs as the migrating
-- superuser after every migration. The catalog block is read-only; the
-- behaviour block runs in a transaction that is rolled back; the last block
-- re-runs the migration and removes the one user it creates, so the HTTP
-- tests that follow start from the same empty database.

-- ---------------------------------------------------------------------------
-- Catalog: columns, constraints, grants, RLS, functions and triggers
-- ---------------------------------------------------------------------------
DO $$
DECLARE
  v_failures text[] := '{}';
  v_column record;
  v_table regclass;
  v_role text;
  v_privilege text;
  v_fn regprocedure;
  v_create constant regprocedure := to_regprocedure(
    'public.create_budget_plan_proposal(text, bigint, int, bigint, date, numeric, jsonb, text, text, boolean, uuid, text, bigint, bigint, text, text, bigint, bigint, text, numeric, numeric, date, numeric)');
  v_cancel constant regprocedure := to_regprocedure('public.cancel_budget_plan_proposal(uuid)');
  v_bump constant regprocedure := to_regprocedure('public.bump_finance_revision()');
BEGIN
  FOR v_column IN
    SELECT * FROM (VALUES
      ('id', 'uuid'), ('user_id', 'uuid'), ('plan_id', 'bigint'),
      ('chat_session_id', 'bigint'), ('kind', 'text'), ('status', 'text'),
      ('plan_version', 'integer'), ('source_revision', 'bigint'),
      ('local_date', 'date'), ('account_id', 'bigint'), ('category_id', 'bigint'),
      ('group_key', 'text'), ('amount', 'numeric'), ('description', 'text'),
      ('options', 'jsonb'), ('digest', 'text'), ('algorithm_version', 'text'),
      ('floor_acknowledgement_required', 'boolean'),
      ('expires_at', 'timestamp with time zone'), ('applied_event_id', 'bigint'),
      ('idempotency_key', 'uuid'), ('request_fingerprint', 'text'),
      ('created_at', 'timestamp with time zone'),
      ('goal_id', 'bigint'), ('goal_is_new', 'boolean'), ('goal_name', 'text'),
      ('goal_target_amount', 'numeric'), ('goal_current_amount', 'numeric'),
      ('goal_target_date', 'date'), ('goal_sets_target_date', 'boolean'),
      ('goal_saved_amount', 'numeric')
    ) AS expected(name, type)
  LOOP
    IF NOT EXISTS (
      SELECT 1 FROM information_schema.columns
       WHERE table_schema = 'public' AND table_name = 'budget_plan_proposals'
         AND column_name = v_column.name AND data_type = v_column.type
    ) THEN
      v_failures := v_failures || ('budget_plan_proposals.' || v_column.name || ' is not ' || v_column.type);
    END IF;
  END LOOP;
  IF (SELECT count(*) FROM information_schema.columns
       WHERE table_schema = 'public' AND table_name = 'budget_plan_proposals') <> 31 THEN
    v_failures := v_failures || 'budget_plan_proposals does not have exactly 31 columns'::text;
  END IF;
  IF NOT EXISTS (
    SELECT 1 FROM information_schema.columns
     WHERE table_schema = 'public' AND table_name = 'finance_revisions'
       AND column_name = 'revision' AND data_type = 'bigint'
  ) THEN
    v_failures := v_failures || 'finance_revisions.revision is not bigint'::text;
  END IF;

  -- B21: one unique key on (user_id, idempotency_key), whatever the kind.
  IF NOT EXISTS (
    SELECT 1 FROM pg_constraint c
     WHERE c.conrelid = 'public.budget_plan_proposals'::regclass
       AND c.contype = 'u'
       AND c.conkey = ARRAY[
         (SELECT attnum FROM pg_attribute WHERE attrelid = c.conrelid AND attname = 'user_id'),
         (SELECT attnum FROM pg_attribute WHERE attrelid = c.conrelid AND attname = 'idempotency_key')]
  ) THEN
    v_failures := v_failures || 'no unique (user_id, idempotency_key) on budget_plan_proposals'::text;
  END IF;

  -- B22: every foreign key of the new tables leads an index.
  v_failures := v_failures || ARRAY(
    SELECT 'unindexed foreign key ' || c.conname
      FROM pg_constraint c
     WHERE c.conrelid IN ('public.budget_plan_proposals'::regclass, 'public.finance_revisions'::regclass)
       AND c.contype = 'f'
       AND NOT EXISTS (
         SELECT 1 FROM pg_index i
          WHERE i.indrelid = c.conrelid AND i.indkey[0] = c.conkey[1]));

  -- B18: no direct write for anon or authenticated; the owner reads by RLS.
  FOREACH v_table IN ARRAY ARRAY[
    'public.budget_plan_proposals', 'public.finance_revisions', 'public.budget_plan_events'
  ]::regclass[] LOOP
    FOREACH v_role IN ARRAY ARRAY['anon', 'authenticated'] LOOP
      FOREACH v_privilege IN ARRAY ARRAY['INSERT', 'UPDATE', 'DELETE', 'TRUNCATE'] LOOP
        IF has_table_privilege(v_role, v_table, v_privilege) THEN
          v_failures := v_failures || (v_role || ' has ' || v_privilege || ' on ' || v_table::text);
        END IF;
      END LOOP;
    END LOOP;
    IF NOT has_table_privilege('authenticated', v_table, 'SELECT') THEN
      v_failures := v_failures || ('authenticated cannot SELECT ' || v_table::text);
    END IF;
    IF has_table_privilege('anon', v_table, 'SELECT') THEN
      v_failures := v_failures || ('anon can SELECT ' || v_table::text);
    END IF;
  END LOOP;
  FOREACH v_table IN ARRAY ARRAY[
    'public.budget_plan_proposals', 'public.finance_revisions'
  ]::regclass[] LOOP
    IF NOT (SELECT relrowsecurity FROM pg_class WHERE oid = v_table) THEN
      v_failures := v_failures || ('RLS is off on ' || v_table::text);
    END IF;
    IF EXISTS (SELECT 1 FROM pg_policy WHERE polrelid = v_table AND polcmd <> 'r') THEN
      v_failures := v_failures || ('a policy other than SELECT exists on ' || v_table::text);
    END IF;
  END LOOP;

  -- SECURITY DEFINER with an empty search_path, never executable by anon.
  IF v_create IS NULL OR v_cancel IS NULL OR v_bump IS NULL THEN
    v_failures := v_failures || 'a proposal or revision function is missing'::text;
  ELSE
    FOREACH v_fn IN ARRAY ARRAY[v_create, v_cancel, v_bump] LOOP
      IF NOT EXISTS (
        SELECT 1 FROM pg_proc
         WHERE oid = v_fn AND prosecdef AND 'search_path=""' = ANY (proconfig)
      ) THEN
        v_failures := v_failures || ('not SECURITY DEFINER with search_path="" ' || v_fn::text);
      END IF;
      IF has_function_privilege('anon', v_fn, 'EXECUTE') THEN
        v_failures := v_failures || ('anon can execute ' || v_fn::text);
      END IF;
    END LOOP;
    FOREACH v_fn IN ARRAY ARRAY[v_create, v_cancel] LOOP
      IF NOT has_function_privilege('authenticated', v_fn, 'EXECUTE') THEN
        v_failures := v_failures || ('authenticated cannot execute ' || v_fn::text);
      END IF;
    END LOOP;
    IF has_function_privilege('authenticated', v_bump, 'EXECUTE') THEN
      v_failures := v_failures || 'authenticated can execute bump_finance_revision()'::text;
    END IF;

    -- Three statement-level triggers on each of the five tables.
    IF (SELECT count(*) FROM pg_trigger t
         WHERE t.tgfoid = v_bump AND NOT t.tgisinternal
           AND (t.tgtype & 1) = 0
           AND t.tgrelid IN (
             'public.transactions'::regclass, 'public.budgets'::regclass,
             'public.categories'::regclass, 'public.budget_plans'::regclass,
             'public.daily_allocations'::regclass)) <> 15 THEN
      v_failures := v_failures || 'expected 15 statement-level revision triggers'::text;
    END IF;
  END IF;

  IF cardinality(v_failures) > 0 THEN
    RAISE EXCEPTION 'Proposal catalog checks failed:%', E'\n  - ' || array_to_string(v_failures, E'\n  - ');
  END IF;
END;
$$;

-- ---------------------------------------------------------------------------
-- Behaviour, rolled back
-- ---------------------------------------------------------------------------
-- A writing statement raises the revision at least once; it may raise it
-- more, so the checks below only require it to grow.
BEGIN;

CREATE FUNCTION pg_temp.rev(p_user uuid) RETURNS bigint LANGUAGE sql AS $$
  SELECT COALESCE((SELECT revision FROM public.finance_revisions WHERE user_id = p_user), 0)
$$;

CREATE FUNCTION pg_temp.check(p_ok boolean, p_label text) RETURNS void LANGUAGE plpgsql AS $$
BEGIN
  IF p_ok IS NOT TRUE THEN
    RAISE EXCEPTION 'Proposal behaviour check failed: %', p_label;
  END IF;
END;
$$;

-- Calls create_budget_plan_proposal as p_user through the authenticated role.
CREATE FUNCTION pg_temp.propose(
  p_user uuid, p_plan bigint, p_revision bigint, p_key uuid, p_fingerprint text,
  p_account bigint DEFAULT NULL, p_category bigint DEFAULT NULL,
  p_session bigint DEFAULT NULL, p_floor boolean DEFAULT false
) RETURNS public.budget_plan_proposals LANGUAGE plpgsql AS $$
DECLARE
  v_row public.budget_plan_proposals;
BEGIN
  PERFORM set_config('request.jwt.claims',
    json_build_object('sub', p_user, 'role', 'authenticated')::text, true);
  SET LOCAL ROLE authenticated;
  SELECT * INTO v_row FROM public.create_budget_plan_proposal(
    'PURCHASE', p_plan, 1, p_revision, (now() AT TIME ZONE 'Asia/Ho_Chi_Minh')::date,
    100, '[]'::jsonb, repeat('a', 64), 'test', p_floor, p_key, p_fingerprint,
    p_account, p_category, 'lifestyle', NULL, p_session);
  RESET ROLE;
  RETURN v_row;
END;
$$;

-- The SQLSTATE the same call raises, or OK. The subtransaction of the
-- handler also undoes the role switch.
CREATE FUNCTION pg_temp.propose_error(
  p_user uuid, p_plan bigint, p_revision bigint, p_key uuid, p_fingerprint text,
  p_account bigint DEFAULT NULL, p_category bigint DEFAULT NULL,
  p_session bigint DEFAULT NULL
) RETURNS text LANGUAGE plpgsql AS $$
BEGIN
  PERFORM pg_temp.propose(p_user, p_plan, p_revision, p_key, p_fingerprint,
    p_account, p_category, p_session);
  RETURN 'OK';
EXCEPTION WHEN OTHERS THEN
  RETURN SQLSTATE;
END;
$$;

-- Cancels as p_user; the new status, or the SQLSTATE it raised.
CREATE FUNCTION pg_temp.cancel(p_user uuid, p_id uuid) RETURNS text LANGUAGE plpgsql AS $$
DECLARE
  v_status text;
BEGIN
  PERFORM set_config('request.jwt.claims',
    json_build_object('sub', p_user, 'role', 'authenticated')::text, true);
  SET LOCAL ROLE authenticated;
  SELECT status INTO v_status FROM public.cancel_budget_plan_proposal(p_id);
  RESET ROLE;
  RETURN v_status;
EXCEPTION WHEN OTHERS THEN
  RETURN SQLSTATE;
END;
$$;

CREATE FUNCTION pg_temp.plan(p_user uuid) RETURNS bigint LANGUAGE sql AS $$
  INSERT INTO public.budget_plans (
    user_id, status, total_income, duration_days, start_date,
    spendable_budget, daily_allowance)
  VALUES (p_user, 'ACTIVE', 3000, 30, CURRENT_DATE, 3000, 100)
  RETURNING id
$$;

DO $$
DECLARE
  u1 constant uuid := gen_random_uuid();
  u2 constant uuid := gen_random_uuid();
  u3 constant uuid := gen_random_uuid();
  v_wallet bigint;
  v_wallet2 bigint;
  v_wallet3 bigint;
  v_transaction bigint;
  v_budget bigint;
  v_category bigint;
  v_session bigint;
  v_plan bigint;
  v_plan2 bigint;
  v_plan3 bigint;
  v_row public.budget_plan_proposals;
  v_id uuid;
  v_r1 bigint;
  v_r2 bigint;
  v_r3 bigint;
  v_refused boolean;
BEGIN
  INSERT INTO auth.users (id, email, aud, role) VALUES
    (u1, u1::text || '@example.com', 'authenticated', 'authenticated'),
    (u2, u2::text || '@example.com', 'authenticated', 'authenticated'),
    (u3, u3::text || '@example.com', 'authenticated', 'authenticated');
  SELECT id INTO v_wallet FROM public.accounts WHERE user_id = u1 LIMIT 1;
  SELECT id INTO v_wallet2 FROM public.accounts WHERE user_id = u2 LIMIT 1;
  SELECT id INTO v_wallet3 FROM public.accounts WHERE user_id = u3 LIMIT 1;

  -- INSERT ... ON CONFLICT DO UPDATE fires both statement triggers. The
  -- revision only grows, possibly by more than one; an upsert whose rows all
  -- conflict reaches only the UPDATE trigger, so it proves that branch too.
  v_plan := pg_temp.plan(u1);
  INSERT INTO public.daily_allocations (plan_id, day_index, alloc_date, group_key, pillar, amount)
  VALUES (v_plan, 1, CURRENT_DATE, 'food', 'needs', 50);
  v_r1 := pg_temp.rev(u1);
  INSERT INTO public.daily_allocations (plan_id, day_index, alloc_date, group_key, pillar, amount)
  VALUES (v_plan, 1, CURRENT_DATE, 'food', 'needs', 60),
         (v_plan, 1, CURRENT_DATE, 'transport', 'needs', 20)
  ON CONFLICT (plan_id, day_index, group_key) DO UPDATE SET amount = EXCLUDED.amount;
  PERFORM pg_temp.check(pg_temp.rev(u1) > v_r1, 'an upsert that inserts and updates raises it');
  v_r1 := pg_temp.rev(u1);
  INSERT INTO public.daily_allocations (plan_id, day_index, alloc_date, group_key, pillar, amount)
  VALUES (v_plan, 1, CURRENT_DATE, 'food', 'needs', 70)
  ON CONFLICT (plan_id, day_index, group_key) DO UPDATE SET amount = EXCLUDED.amount;
  PERFORM pg_temp.check(pg_temp.rev(u1) > v_r1, 'an upsert that only updates raises it');
  DELETE FROM public.budget_plans WHERE id = v_plan;

  -- transactions: insert, update and delete each raise only the owner.
  v_r2 := pg_temp.rev(u2);
  v_r1 := pg_temp.rev(u1);
  INSERT INTO public.transactions (user_id, account_id, amount, transaction_type)
  VALUES (u1, v_wallet, 10, 'expense') RETURNING id INTO v_transaction;
  PERFORM pg_temp.check(pg_temp.rev(u1) > v_r1, 'transactions insert');
  v_r1 := pg_temp.rev(u1);
  UPDATE public.transactions SET amount = 20 WHERE id = v_transaction;
  PERFORM pg_temp.check(pg_temp.rev(u1) > v_r1, 'transactions update');
  v_r1 := pg_temp.rev(u1);
  DELETE FROM public.transactions WHERE id = v_transaction;
  PERFORM pg_temp.check(pg_temp.rev(u1) > v_r1, 'transactions delete');

  -- budgets.
  v_r1 := pg_temp.rev(u1);
  INSERT INTO public.budgets (user_id, pillar, month_year, limit_amount)
  VALUES (u1, 'wants', DATE '2026-11-01', 100) RETURNING id INTO v_budget;
  PERFORM pg_temp.check(pg_temp.rev(u1) > v_r1, 'budgets insert');
  v_r1 := pg_temp.rev(u1);
  UPDATE public.budgets SET limit_amount = 200 WHERE id = v_budget;
  PERFORM pg_temp.check(pg_temp.rev(u1) > v_r1, 'budgets update');
  v_r1 := pg_temp.rev(u1);
  DELETE FROM public.budgets WHERE id = v_budget;
  PERFORM pg_temp.check(pg_temp.rev(u1) > v_r1, 'budgets delete');

  -- A user's own category.
  v_r1 := pg_temp.rev(u1);
  INSERT INTO public.categories (user_id, name) VALUES (u1, 'Riêng') RETURNING id INTO v_category;
  PERFORM pg_temp.check(pg_temp.rev(u1) > v_r1, 'own category insert');
  v_r1 := pg_temp.rev(u1);
  UPDATE public.categories SET icon = 'star' WHERE id = v_category;
  PERFORM pg_temp.check(pg_temp.rev(u1) > v_r1, 'own category update');
  v_r1 := pg_temp.rev(u1);
  DELETE FROM public.categories WHERE id = v_category;
  PERFORM pg_temp.check(pg_temp.rev(u1) > v_r1, 'own category delete');
  PERFORM pg_temp.check(pg_temp.rev(u2) = v_r2, 'the owner''s writes leave another user alone');

  -- budget_plans and daily_allocations.
  v_r1 := pg_temp.rev(u1);
  v_plan := pg_temp.plan(u1);
  PERFORM pg_temp.check(pg_temp.rev(u1) > v_r1, 'budget_plans insert');
  v_r1 := pg_temp.rev(u1);
  UPDATE public.budget_plans SET daily_allowance = 90 WHERE id = v_plan;
  PERFORM pg_temp.check(pg_temp.rev(u1) > v_r1, 'budget_plans update');
  v_r1 := pg_temp.rev(u1);
  INSERT INTO public.daily_allocations (plan_id, day_index, alloc_date, group_key, pillar, amount)
  VALUES (v_plan, 1, CURRENT_DATE, 'food', 'needs', 50),
         (v_plan, 1, CURRENT_DATE, 'transport', 'needs', 20),
         (v_plan, 1, CURRENT_DATE, 'lifestyle', 'wants', 30);
  PERFORM pg_temp.check(pg_temp.rev(u1) > v_r1, 'daily_allocations insert');
  -- Statement-level: three rows do not raise it three times.
  PERFORM pg_temp.check(pg_temp.rev(u1) < v_r1 + 3, 'daily_allocations insert is not per row');
  v_r1 := pg_temp.rev(u1);
  UPDATE public.daily_allocations SET amount = amount WHERE plan_id = v_plan;
  PERFORM pg_temp.check(pg_temp.rev(u1) > v_r1, 'an update writing the old value still counts');
  v_r1 := pg_temp.rev(u1);
  DELETE FROM public.daily_allocations WHERE plan_id = v_plan AND group_key = 'food';
  PERFORM pg_temp.check(pg_temp.rev(u1) > v_r1, 'daily_allocations delete');
  PERFORM pg_temp.check(pg_temp.rev(u2) = v_r2, 'daily_allocations leave another user alone');

  -- Moving a plan to another owner raises the old and the new owner.
  v_r1 := pg_temp.rev(u1);
  UPDATE public.budget_plans SET user_id = u2 WHERE id = v_plan;
  PERFORM pg_temp.check(pg_temp.rev(u1) > v_r1 AND pg_temp.rev(u2) > v_r2,
    'an owner change raises both owners');
  UPDATE public.budget_plans SET user_id = u1 WHERE id = v_plan;

  -- Deleting a plan cascades to its allocations without an error.
  v_r1 := pg_temp.rev(u1);
  DELETE FROM public.budget_plans WHERE id = v_plan;
  PERFORM pg_temp.check(pg_temp.rev(u1) > v_r1, 'budget_plans delete with its allocations');
  PERFORM pg_temp.check(
    NOT EXISTS (SELECT 1 FROM public.daily_allocations WHERE plan_id = v_plan),
    'the allocations went with the plan');

  -- A system category raises every user.
  v_r1 := pg_temp.rev(u1); v_r2 := pg_temp.rev(u2);
  INSERT INTO public.categories (user_id, name) VALUES (NULL, 'Hệ thống A'), (NULL, 'Hệ thống B');
  PERFORM pg_temp.check(pg_temp.rev(u1) > v_r1 AND pg_temp.rev(u2) > v_r2,
    'system category insert raises every user');
  v_r1 := pg_temp.rev(u1); v_r2 := pg_temp.rev(u2);
  UPDATE public.categories SET icon = 'star' WHERE user_id IS NULL AND name LIKE 'Hệ thống %';
  PERFORM pg_temp.check(pg_temp.rev(u1) > v_r1 AND pg_temp.rev(u2) > v_r2,
    'system category update raises every user');
  PERFORM pg_temp.check(pg_temp.rev(u1) < v_r1 + 2, 'a batch of system categories is not per row');
  v_r1 := pg_temp.rev(u1); v_r2 := pg_temp.rev(u2);
  DELETE FROM public.categories WHERE user_id IS NULL AND name LIKE 'Hệ thống %';
  PERFORM pg_temp.check(pg_temp.rev(u1) > v_r1 AND pg_temp.rev(u2) > v_r2,
    'system category delete raises every user');

  -- A user with no revision row, as before this migration: the first
  -- proposal creates the row at 0 and locks it.
  v_plan3 := pg_temp.plan(u3);
  DELETE FROM public.finance_revisions WHERE user_id = u3;
  v_row := pg_temp.propose(u3, v_plan3, 0, 'bbbbbbbb-0000-4000-8000-000000000001', repeat('1', 64),
    p_floor => true);
  PERFORM pg_temp.check(
    (SELECT revision FROM public.finance_revisions WHERE user_id = u3) = 0,
    'the first proposal creates the revision row at 0');
  PERFORM pg_temp.check(v_row.status = 'ACTIVE' AND v_row.source_revision = 0,
    'the proposal is ACTIVE at revision 0');
  PERFORM pg_temp.check(v_row.floor_acknowledgement_required, 'the floor flag is stored');
  PERFORM pg_temp.check(v_row.expires_at = LEAST(now() + interval '10 minutes',
      (((now() AT TIME ZONE 'Asia/Ho_Chi_Minh')::date + 1)::timestamp AT TIME ZONE 'Asia/Ho_Chi_Minh')),
    'expiry is ten minutes or the end of the Vietnam day');
  PERFORM pg_temp.check(v_row.expires_at > now()
      AND v_row.expires_at <= now() + interval '10 minutes', 'expiry lies within ten minutes');
  -- The same request returns the stored row; another one cannot reuse the key.
  PERFORM pg_temp.check(
    (pg_temp.propose(u3, v_plan3, 0, 'bbbbbbbb-0000-4000-8000-000000000001', repeat('1', 64))).id
      = v_row.id, 'a repeated request returns the stored proposal');
  PERFORM pg_temp.check(
    pg_temp.propose_error(u3, v_plan3, 0, 'bbbbbbbb-0000-4000-8000-000000000001', repeat('2', 64))
      = 'PT409', 'another request cannot reuse the key');

  -- A finance write raises the revision to 1, and the old snapshot is stale.
  INSERT INTO public.transactions (user_id, account_id, amount, transaction_type)
  VALUES (u3, v_wallet3, 10, 'expense');
  PERFORM pg_temp.check(pg_temp.rev(u3) = 1, 'the next finance write raises it to 1');
  PERFORM pg_temp.check(
    pg_temp.propose_error(u3, v_plan3, 0, gen_random_uuid(), repeat('3', 64)) = 'PT409',
    'a proposal at the old revision is a conflict');
  PERFORM pg_temp.check(
    pg_temp.propose_error(u3, v_plan3, 1, gen_random_uuid(), repeat('4', 64)) = 'OK',
    'a proposal at the current revision is stored');

  -- References of another user are refused.
  INSERT INTO public.categories (user_id, name) VALUES (u1, 'Của người khác') RETURNING id INTO v_category;
  INSERT INTO public.ai_chat_sessions (user_id) VALUES (u1) RETURNING id INTO v_session;
  PERFORM pg_temp.check(
    pg_temp.propose_error(u3, v_plan3, pg_temp.rev(u3), gen_random_uuid(), repeat('5', 64),
      p_account => v_wallet) = '22023', 'another user''s wallet is refused');
  PERFORM pg_temp.check(
    pg_temp.propose_error(u3, v_plan3, pg_temp.rev(u3), gen_random_uuid(), repeat('5', 64),
      p_category => v_category) = '22023', 'another user''s category is refused');
  PERFORM pg_temp.check(
    pg_temp.propose_error(u3, v_plan3, pg_temp.rev(u3), gen_random_uuid(), repeat('5', 64),
      p_session => v_session) = '22023', 'another user''s chat session is refused');
  PERFORM pg_temp.check(
    pg_temp.propose_error(u1, v_plan3, pg_temp.rev(u1), gen_random_uuid(), repeat('5', 64))
      = '42501', 'another user''s plan is refused');

  -- An ACTIVE proposal past its expiry is never returned as valid.
  INSERT INTO public.budget_plan_proposals (
    user_id, plan_id, kind, plan_version, source_revision, local_date, amount,
    options, digest, algorithm_version, expires_at, idempotency_key,
    request_fingerprint, created_at)
  VALUES (u3, v_plan3, 'PURCHASE', 1, 1, CURRENT_DATE, 100, '[]', repeat('a', 64), 'test',
    now() - interval '1 minute', 'bbbbbbbb-0000-4000-8000-000000000002', repeat('6', 64),
    now() - interval '20 minutes')
  RETURNING id INTO v_id;
  PERFORM pg_temp.check(
    pg_temp.propose_error(u3, v_plan3, pg_temp.rev(u3),
      'bbbbbbbb-0000-4000-8000-000000000002', repeat('6', 64)) = 'PT409',
    'a retry meeting an expired proposal is a conflict');

  -- Cancel: an expired ACTIVE proposal becomes EXPIRED, a live one
  -- CANCELLED, twice; an applied one is refused; no revision moves.
  v_r3 := pg_temp.rev(u3);
  PERFORM pg_temp.check(pg_temp.cancel(u3, v_id) = 'EXPIRED', 'cancel marks an expired proposal');
  PERFORM pg_temp.check(pg_temp.cancel(u3, v_id) = 'EXPIRED', 'an expired proposal stays expired');
  PERFORM pg_temp.check(pg_temp.cancel(u3, v_row.id) = 'CANCELLED', 'cancel sets CANCELLED');
  PERFORM pg_temp.check(pg_temp.cancel(u3, v_row.id) = 'CANCELLED', 'cancelling again is a no-op');
  PERFORM pg_temp.check(pg_temp.cancel(u1, v_row.id) = '42501', 'another user cannot cancel');
  UPDATE public.budget_plan_proposals SET status = 'APPLIED'
   WHERE user_id = u3 AND request_fingerprint = repeat('4', 64)
  RETURNING id INTO v_id;
  PERFORM pg_temp.check(pg_temp.cancel(u3, v_id) = 'PT409', 'an applied proposal is refused');
  PERFORM pg_temp.check(pg_temp.rev(u3) = v_r3, 'cancel raises no revision');

  -- B21: the key is unique per user across both kinds.
  v_plan2 := pg_temp.plan(u2);
  INSERT INTO public.budget_plan_proposals (
    user_id, plan_id, kind, plan_version, source_revision, local_date, amount,
    options, digest, algorithm_version, expires_at, idempotency_key, request_fingerprint)
  VALUES (u2, v_plan2, 'PURCHASE', 1, 0, CURRENT_DATE, 100, '[]',
    repeat('a', 64), 'test', now() + interval '10 minutes',
    'aaaaaaaa-0000-4000-8000-000000000001', repeat('b', 64));
  v_refused := false;
  BEGIN
    INSERT INTO public.budget_plan_proposals (
      user_id, plan_id, kind, plan_version, source_revision, local_date, amount,
      options, digest, algorithm_version, expires_at, idempotency_key, request_fingerprint,
      goal_is_new, goal_name, goal_target_amount, goal_current_amount, goal_target_date,
      goal_sets_target_date)
    VALUES (u2, v_plan2, 'GOAL', 1, 0, CURRENT_DATE, 100, '[]',
      repeat('c', 64), 'test', now() + interval '10 minutes',
      'aaaaaaaa-0000-4000-8000-000000000001', repeat('d', 64),
      true, 'Đà Lạt', 100, 0, CURRENT_DATE + 30, false);
  EXCEPTION WHEN unique_violation THEN
    v_refused := true;
  END;
  PERFORM pg_temp.check(v_refused, 'a GOAL proposal cannot reuse a PURCHASE key');

  -- Deleting a user cascades through every trigger without an FK error.
  INSERT INTO public.transactions (user_id, account_id, amount, transaction_type)
  VALUES (u2, v_wallet2, 10, 'expense');
  DELETE FROM auth.users WHERE id = u2;
  PERFORM pg_temp.check(
    NOT EXISTS (SELECT 1 FROM public.finance_revisions WHERE user_id = u2)
    AND NOT EXISTS (SELECT 1 FROM public.budget_plan_proposals WHERE user_id = u2),
    'deleting a user removes their revision and proposals');
  PERFORM pg_temp.check(pg_temp.rev(u1) > 0, 'another user keeps their revision');

  RAISE NOTICE 'Proposal and revision behaviour checks passed';
END;
$$;

ROLLBACK;

-- ---------------------------------------------------------------------------
-- Re-running the migration is safe and backfills existing users at 0
-- ---------------------------------------------------------------------------
INSERT INTO auth.users (id, email, aud, role)
VALUES ('cccccccc-0000-4000-8000-000000000001', 'backfill-check@example.com',
        'authenticated', 'authenticated');
-- A plan for the GOAL proposals below; its revision is reset with the rest.
INSERT INTO public.budget_plans (user_id, status, total_income, duration_days, start_date,
  spendable_budget, daily_allowance)
VALUES ('cccccccc-0000-4000-8000-000000000001', 'ACTIVE', 1000, 10, CURRENT_DATE, 1000, 100);
DELETE FROM public.finance_revisions WHERE user_id = 'cccccccc-0000-4000-8000-000000000001';

\i /migrations/202611290001_budget_plan_proposals.sql
-- That re-run puts back the old proposal function; the later body replaces it.
\i /migrations/202611300001_proposal_source_wallet.sql

-- GOAL proposals as the earlier function stored them, without a goal, in a
-- chat session: one open, one open but past its expiry, one cancelled. The
-- goal migration must apply over them.
ALTER TABLE public.budget_plan_proposals DROP CONSTRAINT budget_plan_proposals_goal_fields;
INSERT INTO public.ai_chat_sessions (user_id) VALUES ('cccccccc-0000-4000-8000-000000000001');
INSERT INTO public.budget_plan_proposals (
  user_id, plan_id, kind, status, plan_version, source_revision, local_date, amount,
  options, digest, algorithm_version, expires_at, idempotency_key, request_fingerprint,
  created_at, chat_session_id)
SELECT 'cccccccc-0000-4000-8000-000000000001', p.id, 'GOAL', l.status, 1, 0, CURRENT_DATE, 100,
       '[]', repeat('a', 64), 'legacy', now() + l.ttl, l.key, repeat('b', 64),
       now() - interval '1 hour',
       (SELECT id FROM public.ai_chat_sessions
         WHERE user_id = 'cccccccc-0000-4000-8000-000000000001')
  FROM public.budget_plans p,
       (VALUES ('ACTIVE', interval '10 minutes', 'cccccccc-0000-4000-8000-0000000000a1'::uuid),
               ('ACTIVE', interval '-1 minute', 'cccccccc-0000-4000-8000-0000000000a2'::uuid),
               ('CANCELLED', interval '10 minutes', 'cccccccc-0000-4000-8000-0000000000a3'::uuid))
         AS l(status, ttl, key)
 WHERE p.user_id = 'cccccccc-0000-4000-8000-000000000001';

-- And the goal parameters drop that signature again, so one function remains.
\i /migrations/202612110001_goal_plan_proposals.sql

DO $$
DECLARE
  v_refused boolean := false;
  v_reopen_refused boolean := false;
BEGIN
  -- The old GOAL proposals stay, closed as a cancel would close them.
  IF (SELECT string_agg(status, ',' ORDER BY idempotency_key) FROM public.budget_plan_proposals
       WHERE user_id = 'cccccccc-0000-4000-8000-000000000001')
     IS DISTINCT FROM 'CANCELLED,EXPIRED,CANCELLED' THEN
    RAISE EXCEPTION 'The goal migration did not close the GOAL proposals stored without a goal';
  END IF;
  -- Deleting their chat session still clears it on them.
  DELETE FROM public.ai_chat_sessions WHERE user_id = 'cccccccc-0000-4000-8000-000000000001';
  IF EXISTS (SELECT 1 FROM public.budget_plan_proposals
              WHERE user_id = 'cccccccc-0000-4000-8000-000000000001'
                AND chat_session_id IS NOT NULL) THEN
    RAISE EXCEPTION 'Deleting a chat session did not clear it on the old GOAL proposals';
  END IF;
  -- They cannot be reopened without a goal.
  BEGIN
    UPDATE public.budget_plan_proposals SET status = 'ACTIVE'
     WHERE idempotency_key = 'cccccccc-0000-4000-8000-0000000000a3';
  EXCEPTION WHEN check_violation THEN
    v_reopen_refused := true;
  END;
  IF NOT v_reopen_refused THEN
    RAISE EXCEPTION 'An old GOAL proposal without its goal was reopened';
  END IF;
  -- And a GOAL proposal without its goal is still refused from now on.
  BEGIN
    INSERT INTO public.budget_plan_proposals (
      user_id, plan_id, kind, plan_version, source_revision, local_date, amount,
      options, digest, algorithm_version, expires_at, idempotency_key, request_fingerprint)
    SELECT user_id, id, 'GOAL', 1, 0, CURRENT_DATE, 100, '[]', repeat('a', 64), 'legacy',
           now() + interval '10 minutes', gen_random_uuid(), repeat('b', 64)
      FROM public.budget_plans WHERE user_id = 'cccccccc-0000-4000-8000-000000000001';
  EXCEPTION WHEN check_violation THEN
    v_refused := true;
  END;
  IF NOT v_refused THEN
    RAISE EXCEPTION 'A GOAL proposal without its goal was stored after the goal migration';
  END IF;
  IF NOT EXISTS (
    SELECT 1 FROM public.finance_revisions
     WHERE user_id = 'cccccccc-0000-4000-8000-000000000001' AND revision = 0
  ) THEN
    RAISE EXCEPTION 'The migration did not backfill an existing user at revision 0';
  END IF;
  -- Two overloads would make a call by name ambiguous to PostgREST (PGRST203).
  IF (SELECT count(*) FROM pg_proc
       WHERE proname = 'create_budget_plan_proposal'
         AND pronamespace = 'public'::regnamespace) <> 1 THEN
    RAISE EXCEPTION 'create_budget_plan_proposal does not have exactly one overload';
  END IF;
END;
$$;

DELETE FROM auth.users WHERE id = 'cccccccc-0000-4000-8000-000000000001';
