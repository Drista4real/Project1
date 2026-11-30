-- The source wallet of a purchase proposal (202611300001). Runs as the
-- migrating superuser after every migration, in a transaction that is rolled
-- back, so the HTTP tests that follow start from the same database.
BEGIN;

CREATE FUNCTION pg_temp.check(p_ok boolean, p_label text) RETURNS void LANGUAGE plpgsql AS $$
BEGIN
  IF p_ok IS NOT TRUE THEN
    RAISE EXCEPTION 'Source wallet check failed: %', p_label;
  END IF;
END;
$$;

-- Calls create_budget_plan_proposal as p_user at the user's current revision.
CREATE FUNCTION pg_temp.propose(
  p_user uuid, p_plan bigint, p_account bigint, p_key uuid, p_fingerprint text
) RETURNS public.budget_plan_proposals LANGUAGE plpgsql AS $$
DECLARE
  v_row public.budget_plan_proposals;
  v_revision bigint := COALESCE(
    (SELECT revision FROM public.finance_revisions WHERE user_id = p_user), 0);
BEGIN
  PERFORM set_config('request.jwt.claims',
    json_build_object('sub', p_user, 'role', 'authenticated')::text, true);
  SET LOCAL ROLE authenticated;
  SELECT * INTO v_row FROM public.create_budget_plan_proposal(
    'PURCHASE', p_plan, 1, v_revision, (now() AT TIME ZONE 'Asia/Ho_Chi_Minh')::date,
    100, '[]'::jsonb, repeat('a', 64), 'test', false, p_key, p_fingerprint,
    p_account, NULL, 'lifestyle', NULL, NULL);
  RESET ROLE;
  RETURN v_row;
END;
$$;

-- The SQLSTATE the same call raises, or OK.
CREATE FUNCTION pg_temp.propose_error(
  p_user uuid, p_plan bigint, p_account bigint
) RETURNS text LANGUAGE plpgsql AS $$
BEGIN
  PERFORM pg_temp.propose(p_user, p_plan, p_account, gen_random_uuid(), repeat('e', 64));
  RETURN 'OK';
EXCEPTION WHEN OTHERS THEN
  RETURN SQLSTATE;
END;
$$;

CREATE FUNCTION pg_temp.status(p_id uuid) RETURNS text LANGUAGE sql AS $$
  SELECT status FROM public.budget_plan_proposals WHERE id = p_id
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
  v_cash bigint;
  v_bank bigint;
  v_archived bigint;
  v_foreign bigint;
  v_plan bigint;
  v_other_plan bigint;
  v_first public.budget_plan_proposals;
  v_same public.budget_plan_proposals;
  v_switched public.budget_plan_proposals;
  v_other public.budget_plan_proposals;
  v_replayed public.budget_plan_proposals;
  v_expired uuid;
BEGIN
  INSERT INTO auth.users (id, email, aud, role) VALUES
    (u1, u1::text || '@example.com', 'authenticated', 'authenticated'),
    (u2, u2::text || '@example.com', 'authenticated', 'authenticated');
  SELECT id INTO v_cash FROM public.accounts WHERE user_id = u1 ORDER BY id LIMIT 1;
  SELECT id INTO v_foreign FROM public.accounts WHERE user_id = u2 ORDER BY id LIMIT 1;
  INSERT INTO public.accounts (user_id, name, account_type)
  VALUES (u1, 'Ngân hàng', 'bank') RETURNING id INTO v_bank;
  INSERT INTO public.accounts (user_id, name, account_type, is_archived)
  VALUES (u1, 'Ví cũ', 'cash', true) RETURNING id INTO v_archived;
  v_plan := pg_temp.plan(u1);
  v_other_plan := pg_temp.plan(u1);

  -- The wallet must be the owner's and still in use.
  PERFORM pg_temp.check(pg_temp.propose_error(u1, v_plan, v_archived) = '22023',
    'an archived wallet is refused');
  PERFORM pg_temp.check(pg_temp.propose_error(u1, v_plan, v_foreign) = '22023',
    'another user''s wallet is refused');
  PERFORM pg_temp.check(
    NOT EXISTS (SELECT 1 FROM public.budget_plan_proposals WHERE user_id = u1),
    'a refused wallet stores nothing');

  -- The wallet is stored with the proposal.
  v_first := pg_temp.propose(u1, v_plan, v_cash,
    'dddddddd-0000-4000-8000-000000000001', repeat('1', 64));
  PERFORM pg_temp.check(v_first.account_id = v_cash AND v_first.status = 'ACTIVE',
    'the proposal stores its wallet');

  -- Another proposal with the same wallet leaves the first one alone.
  v_same := pg_temp.propose(u1, v_plan, v_cash,
    'dddddddd-0000-4000-8000-000000000002', repeat('2', 64));
  PERFORM pg_temp.check(pg_temp.status(v_first.id) = 'ACTIVE',
    'the same wallet does not invalidate the earlier proposal');

  -- An ACTIVE proposal already past its expiry, with the old wallet.
  INSERT INTO public.budget_plan_proposals (
    user_id, plan_id, kind, plan_version, source_revision, local_date, account_id,
    amount, options, digest, algorithm_version, expires_at, idempotency_key,
    request_fingerprint, created_at)
  VALUES (u1, v_plan, 'PURCHASE', 1, 0, CURRENT_DATE, v_cash, 100, '[]',
    repeat('a', 64), 'test', now() - interval '1 minute',
    'dddddddd-0000-4000-8000-000000000003', repeat('3', 64), now() - interval '20 minutes')
  RETURNING id INTO v_expired;
  -- A proposal of another plan, with the old wallet.
  v_other := pg_temp.propose(u1, v_other_plan, v_cash,
    'dddddddd-0000-4000-8000-000000000004', repeat('4', 64));

  -- Changing the wallet invalidates the earlier proposals of the plan.
  v_switched := pg_temp.propose(u1, v_plan, v_bank,
    'dddddddd-0000-4000-8000-000000000005', repeat('5', 64));
  PERFORM pg_temp.check(v_switched.status = 'ACTIVE' AND v_switched.account_id = v_bank,
    'the proposal with the new wallet is ACTIVE');
  PERFORM pg_temp.check(
    pg_temp.status(v_first.id) = 'CANCELLED' AND pg_temp.status(v_same.id) = 'CANCELLED',
    'changing the wallet cancels the live proposals with the old one');
  PERFORM pg_temp.check(pg_temp.status(v_expired) = 'EXPIRED',
    'changing the wallet marks an overdue proposal EXPIRED');
  PERFORM pg_temp.check(pg_temp.status(v_other.id) = 'ACTIVE',
    'a proposal of another plan stays ACTIVE');

  -- A replayed key returns its stored row and invalidates nothing.
  v_replayed := pg_temp.propose(u1, v_plan, v_cash,
    'dddddddd-0000-4000-8000-000000000001', repeat('1', 64));
  PERFORM pg_temp.check(v_replayed.id = v_first.id AND v_replayed.status = 'CANCELLED',
    'a replay returns the invalidated proposal as it is');
  PERFORM pg_temp.check(pg_temp.status(v_switched.id) = 'ACTIVE',
    'a replay does not invalidate the newer proposal');

  -- A proposal without a wallet chose none, so it voids nothing.
  PERFORM pg_temp.propose(u1, v_plan, NULL,
    'dddddddd-0000-4000-8000-000000000006', repeat('6', 64));
  PERFORM pg_temp.check(pg_temp.status(v_switched.id) = 'ACTIVE',
    'a proposal without a wallet leaves the proposals with one alone');

  RAISE NOTICE 'Source wallet checks passed';
END;
$$;

ROLLBACK;
