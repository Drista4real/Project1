-- Confirming a stored proposal (202611300002). Runs as the migrating
-- superuser after every migration, in a transaction that is rolled back, so
-- the HTTP tests that follow start from the same database.
--
-- The figures are the example of docs/large-purchase-rebalance section 3,
-- cut by the Python engine (propose_rebalance): plan day 5 of 30, 400,000
-- spent, a purchase of 1,500,000, groups food 60,000 / lifestyle 25,000 /
-- transport 15,000 a day.
BEGIN;

CREATE FUNCTION pg_temp.check(p_ok boolean, p_label text) RETURNS void LANGUAGE plpgsql AS $$
BEGIN
  IF p_ok IS NOT TRUE THEN
    RAISE EXCEPTION 'Confirm proposal check failed: %', p_label;
  END IF;
END;
$$;

CREATE FUNCTION pg_temp.today() RETURNS date LANGUAGE sql AS $$
  SELECT (now() AT TIME ZONE 'Asia/Ho_Chi_Minh')::date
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

-- A user on day 5 of a 30-day plan who already spent 400,000. Returns the
-- plan id; the user's first wallet is the default one.
CREATE FUNCTION pg_temp.setup(p_user uuid, p_floor numeric) RETURNS bigint LANGUAGE plpgsql AS $$
DECLARE
  v_plan bigint;
  v_start date := pg_temp.today() - 4;
BEGIN
  INSERT INTO auth.users (id, email, aud, role)
  VALUES (p_user, p_user::text || '@example.com', 'authenticated', 'authenticated');
  INSERT INTO public.budget_plans (
    user_id, status, total_income, duration_days, fixed_expenses, savings_target,
    start_date, spendable_budget, daily_allowance, survival_floor)
  VALUES (p_user, 'ACTIVE', 8000000, 30, 3000000, 2000000, v_start, 3000000, 100000, p_floor)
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

-- The options the backend stores for the example; p_food lets a test forge them.
CREATE FUNCTION pg_temp.options(p_option text, p_food text DEFAULT '33846.15') RETURNS jsonb
LANGUAGE sql AS $$
  SELECT jsonb_build_array(
    jsonb_build_object(
      'option_id', p_option, 'action', 'APPLY', 'label', 'Đã mua',
      'floor_acknowledgement_required', p_option = 'APPLY_BELOW_FLOOR',
      'allocations', jsonb_build_array(
        jsonb_build_object('group_key', 'food', 'pillar', 'needs', 'daily_amount', p_food),
        jsonb_build_object('group_key', 'lifestyle', 'pillar', 'wants', 'daily_amount', '0.00'),
        jsonb_build_object('group_key', 'transport', 'pillar', 'needs', 'daily_amount', '8461.54')),
      'daily_allowance_after', '42307.69',
      'unallocated_amount', '0.06'),
    jsonb_build_object(
      'option_id', 'CANCEL', 'action', 'CANCEL', 'label', 'Hoãn lại',
      'floor_acknowledgement_required', false, 'allocations', '[]'::jsonb,
      'daily_allowance_after', NULL, 'unallocated_amount', NULL))
$$;

-- Stores a purchase proposal as the user, at the user's current revision.
CREATE FUNCTION pg_temp.propose(
  p_user uuid, p_plan bigint, p_options jsonb, p_below boolean DEFAULT false,
  p_amount numeric DEFAULT 1500000
) RETURNS uuid LANGUAGE plpgsql AS $$
DECLARE
  v_row public.budget_plan_proposals;
BEGIN
  PERFORM pg_temp.as_user(p_user);
  SET LOCAL ROLE authenticated;
  SELECT * INTO v_row FROM public.create_budget_plan_proposal(
    'PURCHASE', p_plan, 1,
    (SELECT revision FROM public.finance_revisions WHERE user_id = p_user),
    pg_temp.today(), p_amount, p_options, repeat('a', 64), 'rebalance-proposal-v1',
    p_below, gen_random_uuid(), repeat('f', 64),
    pg_temp.wallet(p_user), NULL, 'lifestyle', 'Tai nghe', NULL);
  RESET ROLE;
  RETURN v_row.id;
END;
$$;

-- A chat message of the user's session.
CREATE FUNCTION pg_temp.message(p_user uuid, p_text text, p_sender text DEFAULT 'user')
RETURNS bigint LANGUAGE plpgsql AS $$
DECLARE
  v_session bigint;
  v_id bigint;
BEGIN
  -- The chat guards check the session against the caller.
  PERFORM pg_temp.as_user(p_user);
  SELECT id INTO v_session FROM public.ai_chat_sessions WHERE user_id = p_user LIMIT 1;
  IF v_session IS NULL THEN
    INSERT INTO public.ai_chat_sessions (user_id) VALUES (p_user) RETURNING id INTO v_session;
  END IF;
  INSERT INTO public.ai_chat_messages (session_id, sender, content)
  VALUES (v_session, p_sender, p_text) RETURNING id INTO v_id;
  RETURN v_id;
END;
$$;

-- The message the client sends when the user taps a proposal chip.
CREATE FUNCTION pg_temp.tap(p_user uuid, p_proposal uuid, p_option text) RETURNS bigint
LANGUAGE sql AS $$
  SELECT pg_temp.message(p_user,
    'Trả lời:' || chr(10) || '1. Đã mua (mã đề xuất ' || p_proposal || '/' || p_option || ')')
$$;

CREATE FUNCTION pg_temp.confirm(
  p_user uuid, p_proposal uuid, p_option text, p_message bigint, p_key uuid
) RETURNS jsonb LANGUAGE plpgsql AS $$
DECLARE
  v_result jsonb;
BEGIN
  PERFORM pg_temp.as_user(p_user);
  SET LOCAL ROLE authenticated;
  v_result := public.confirm_budget_plan_proposal(p_proposal, p_option, p_message, p_key);
  RESET ROLE;
  RETURN v_result;
END;
$$;

-- The SQLSTATE of the same call, or OK; a refused call writes nothing.
CREATE FUNCTION pg_temp.confirm_error(
  p_user uuid, p_proposal uuid, p_option text, p_message bigint, p_key uuid
) RETURNS text LANGUAGE plpgsql AS $$
BEGIN
  PERFORM pg_temp.confirm(p_user, p_proposal, p_option, p_message, p_key);
  RETURN 'OK';
EXCEPTION WHEN OTHERS THEN
  RETURN SQLSTATE;
END;
$$;

CREATE FUNCTION pg_temp.purchases(p_user uuid) RETURNS bigint LANGUAGE sql AS $$
  SELECT count(*) FROM public.transactions WHERE user_id = p_user AND amount = 1500000
$$;

-- The SQLSTATE and message of a confirmation, or OK.
CREATE FUNCTION pg_temp.confirm_reason(
  p_user uuid, p_proposal uuid, p_option text, p_message bigint, p_key uuid
) RETURNS text LANGUAGE plpgsql AS $$
BEGIN
  PERFORM pg_temp.confirm(p_user, p_proposal, p_option, p_message, p_key);
  RETURN 'OK';
EXCEPTION WHEN OTHERS THEN
  RETURN SQLSTATE || ' ' || SQLERRM;
END;
$$;

-- Everything a confirmation could write for the user, as one comparable value.
CREATE FUNCTION pg_temp.snapshot(p_user uuid) RETURNS text LANGUAGE sql AS $$
  SELECT concat_ws(' | ',
    (SELECT string_agg(concat_ws(',', id, account_id, amount, transaction_type, transaction_date),
                       ';' ORDER BY id)
       FROM public.transactions WHERE user_id = p_user),
    (SELECT string_agg(concat_ws(',', a.id, a.day_index, a.alloc_date, a.group_key,
                                 a.amount, a.actual_spent), ';' ORDER BY a.id)
       FROM public.daily_allocations a
       JOIN public.budget_plans p ON p.id = a.plan_id
      WHERE p.user_id = p_user),
    (SELECT string_agg(concat_ws(',', id, plan_version, daily_allowance, status), ';' ORDER BY id)
       FROM public.budget_plans WHERE user_id = p_user),
    (SELECT string_agg(concat_ws(',', id, balance), ';' ORDER BY id)
       FROM public.accounts WHERE user_id = p_user),
    (SELECT count(*) FROM public.budget_plan_events WHERE user_id = p_user),
    (SELECT string_agg(concat_ws(',', id, status), ';' ORDER BY id)
       FROM public.budget_plan_proposals WHERE user_id = p_user))
$$;

DO $$
DECLARE
  u1 constant uuid := gen_random_uuid();
  u2 constant uuid := gen_random_uuid();
  k1 constant uuid := gen_random_uuid();
  v_plan bigint;
  v_proposal uuid;
  v_message bigint;
  v_receipt jsonb;
  v_again jsonb;
BEGIN
  v_plan := pg_temp.setup(u1, 10000);
  PERFORM pg_temp.setup(u2, 10000);
  v_proposal := pg_temp.propose(u1, v_plan, pg_temp.options('APPLY'));

  -- Clients cannot reach the shared gate, and anon cannot confirm.
  PERFORM pg_temp.check(
    NOT has_function_privilege('authenticated',
      'public.claim_budget_plan_proposal(uuid, text, uuid, text)', 'EXECUTE')
    AND NOT has_function_privilege('anon',
      'public.confirm_budget_plan_proposal(uuid, text, bigint, uuid)', 'EXECUTE'),
    'the gate is internal and anon cannot confirm');

  -- No evidence of a tap, no write.
  PERFORM pg_temp.check(pg_temp.confirm_error(u1, v_proposal, 'APPLY',
      pg_temp.message(u1, 'Mua luôn'), k1) = '22023',
    'a message without the chip token is no consent');
  PERFORM pg_temp.check(pg_temp.confirm_error(u1, v_proposal, 'APPLY',
      pg_temp.message(u1, 'Mã là ' || v_proposal || '/APPLY)'), k1) = '22023',
    'a quoted id without the chip''s token is no consent');
  PERFORM pg_temp.check(pg_temp.confirm_error(u1, v_proposal, 'APPLY',
      pg_temp.message(u1, '(mã đề xuất ' || v_proposal || '/APPLY)', 'assistant'), k1) = '22023',
    'an assistant message is no consent');
  PERFORM pg_temp.check(pg_temp.confirm_error(u1, v_proposal, 'APPLY',
      pg_temp.tap(u2, v_proposal, 'APPLY'), k1) = '22023',
    'another user''s message is no consent');
  PERFORM pg_temp.check(pg_temp.confirm_error(u1, v_proposal, 'APPLY_BELOW_FLOOR',
      pg_temp.tap(u1, v_proposal, 'APPLY_BELOW_FLOOR'), k1) = '22023',
    'an option the proposal does not offer is refused');
  PERFORM pg_temp.check(pg_temp.confirm_error(u2, v_proposal, 'APPLY',
      pg_temp.tap(u2, v_proposal, 'APPLY'), k1) = '42501',
    'another user''s proposal is not theirs to confirm');
  PERFORM pg_temp.check(pg_temp.confirm_error(u1, v_proposal, 'APPLY',
      pg_temp.tap(u1, v_proposal, 'APPLY'), NULL) = '22023',
    'a tap without an idempotency key is refused');
  PERFORM pg_temp.check(pg_temp.purchases(u1) = 0, 'a refusal writes nothing');

  -- The tapped chip applies the cut computed again in the database.
  v_message := pg_temp.tap(u1, v_proposal, 'APPLY');
  v_receipt := pg_temp.confirm(u1, v_proposal, 'APPLY', v_message, k1);
  PERFORM pg_temp.check((v_receipt ->> 'plan_version')::int = 2
    AND (v_receipt ->> 'daily_allowance_after')::numeric = 42307.69
    AND (v_receipt -> 'after' ->> 'food')::numeric = 33846.15
    AND (v_receipt -> 'after' ->> 'lifestyle')::numeric = 0
    AND jsonb_array_length(v_receipt -> 'warnings') = 1,
    'the receipt holds the cut of the engine');
  PERFORM pg_temp.check(EXISTS (
    SELECT 1 FROM public.transactions t
     WHERE t.id = (v_receipt ->> 'transaction_id')::bigint
       AND t.user_id = u1 AND t.account_id = pg_temp.wallet(u1)
       AND t.amount = 1500000 AND t.transaction_type = 'expense'
       AND t.raw_description = 'Tai nghe'),
    'the purchase is written from the proposal');
  PERFORM pg_temp.check(
    (SELECT amount FROM public.daily_allocations
      WHERE plan_id = v_plan AND group_key = 'food' AND alloc_date = pg_temp.today() - 1) = 60000
    AND NOT EXISTS (SELECT 1 FROM public.daily_allocations
      WHERE plan_id = v_plan AND group_key = 'food' AND alloc_date >= pg_temp.today()
        AND amount <> 33846.15),
    'the cut starts on the proposal''s day');
  PERFORM pg_temp.check(
    (SELECT actual_spent FROM public.daily_allocations
      WHERE plan_id = v_plan AND alloc_date = pg_temp.today() AND group_key = 'lifestyle') = 1500000
    AND (SELECT sum(actual_spent) FROM public.daily_allocations WHERE plan_id = v_plan) = 1500000,
    'the spend lands on the proposal''s group only (B4)');
  PERFORM pg_temp.check(EXISTS (
    SELECT 1 FROM public.budget_plan_proposals p
      JOIN public.budget_plan_events e ON e.id = p.applied_event_id
     WHERE p.id = v_proposal AND p.status = 'APPLIED'
       AND e.event_type = 'PURCHASE_CONFIRMED' AND e.idempotency_key = k1
       AND e.request_fingerprint ~ '^[0-9a-f]{64}$'),
    'the proposal is APPLIED with its PURCHASE_CONFIRMED event');
  PERFORM pg_temp.check(
    (SELECT status FROM public.budget_plans WHERE id = v_plan) = 'REBALANCED',
    'the plan is REBALANCED');

  -- Idempotency (B1): the same key and request replays, even past the TTL.
  UPDATE public.budget_plan_proposals
     SET created_at = now() - interval '1 hour', expires_at = now() - interval '1 minute'
   WHERE id = v_proposal;
  v_again := pg_temp.confirm(u1, v_proposal, 'APPLY', pg_temp.tap(u1, v_proposal, 'APPLY'), k1);
  PERFORM pg_temp.check(v_again = v_receipt AND pg_temp.purchases(u1) = 1,
    'a replay returns the old receipt and writes nothing');
  -- A later write moves the plan on; the key still answers with its receipt.
  UPDATE public.budget_plans SET plan_version = plan_version + 1 WHERE id = v_plan;
  v_again := pg_temp.confirm(u1, v_proposal, 'APPLY', pg_temp.tap(u1, v_proposal, 'APPLY'), k1);
  PERFORM pg_temp.check(v_again = v_receipt AND pg_temp.purchases(u1) = 1,
    'a replay answers after the plan version moved on');
  PERFORM pg_temp.check(pg_temp.confirm_error(u1, v_proposal, 'APPLY_BELOW_FLOOR',
      v_message, k1) = 'PT409',
    'the same key with another request is refused');
  PERFORM pg_temp.check(pg_temp.confirm_error(u1, v_proposal, 'APPLY',
      v_message, gen_random_uuid()) = 'PT409',
    'an applied proposal is not applied again with another key');
  PERFORM pg_temp.check(pg_temp.confirm_error(u2, v_proposal, 'APPLY',
      pg_temp.tap(u2, v_proposal, 'APPLY'), k1) = '42501',
    'a replay answers its owner only');

  RAISE NOTICE 'Confirm proposal: apply and replay checks passed';
END;
$$;

DO $$
DECLARE
  v_user uuid;
  v_plan bigint;
  v_proposal uuid;
  v_code text;
BEGIN
  -- Each case gets its own user: E reads every expense of the owner.

  -- An option the backend never computed (ADR 0013) is refused.
  v_user := gen_random_uuid(); v_plan := pg_temp.setup(v_user, 10000);
  v_proposal := pg_temp.propose(v_user, v_plan, pg_temp.options('APPLY', '50000.00'));
  -- One statement per call: a check in the same statement would read the
  -- snapshot taken before the call wrote anything.
  v_code := pg_temp.confirm_error(v_user, v_proposal, 'APPLY',
    pg_temp.tap(v_user, v_proposal, 'APPLY'), gen_random_uuid());
  PERFORM pg_temp.check(v_code = 'PT409' AND pg_temp.purchases(v_user) = 0,
    'a forged allocation is refused');

  -- B6: a category limit the cut would break, already in place at preview.
  v_user := gen_random_uuid(); v_plan := pg_temp.setup(v_user, 10000);
  INSERT INTO public.categories (user_id, name, pillar)
  VALUES (v_user, 'Thiết yếu', 'needs');
  INSERT INTO public.budgets (user_id, category_id, month_year, limit_amount)
  SELECT v_user, c.id, date_trunc('month', pg_temp.today() - 4)::date, 1800000
    FROM public.categories c WHERE c.user_id = v_user AND c.name = 'Thiết yếu';
  v_proposal := pg_temp.propose(v_user, v_plan, pg_temp.options('APPLY'));
  v_code := pg_temp.confirm_error(v_user, v_proposal, 'APPLY',
    pg_temp.tap(v_user, v_proposal, 'APPLY'), gen_random_uuid());
  PERFORM pg_temp.check(v_code = 'PT409' AND pg_temp.purchases(v_user) = 0,
    'a cut below the category limits is refused');

  -- Below the floor: only the floor chip is consent, and the flag must hold.
  v_user := gen_random_uuid(); v_plan := pg_temp.setup(v_user, 100000);
  v_proposal := pg_temp.propose(v_user, v_plan, pg_temp.options('APPLY'), false);
  PERFORM pg_temp.check(pg_temp.confirm_error(v_user, v_proposal, 'APPLY',
      pg_temp.tap(v_user, v_proposal, 'APPLY'), gen_random_uuid()) = 'PT409',
    'a proposal that hides the floor is refused');
  v_proposal := pg_temp.propose(v_user, v_plan, pg_temp.options('APPLY_BELOW_FLOOR'), true);
  PERFORM pg_temp.check(pg_temp.confirm_error(v_user, v_proposal, 'APPLY',
      pg_temp.tap(v_user, v_proposal, 'APPLY'), gen_random_uuid()) = '22023',
    'below the floor the plain apply is no consent');
  PERFORM pg_temp.check(pg_temp.confirm_error(v_user, v_proposal, 'APPLY_BELOW_FLOOR',
      pg_temp.tap(v_user, v_proposal, 'APPLY_BELOW_FLOOR'), gen_random_uuid()) = 'OK',
    'below the floor the floor chip applies');

  -- B18: a write to a tracked table is seen through the revision. Clients
  -- cannot write daily_allocations (ADR 0017), so the database writes it.
  v_user := gen_random_uuid(); v_plan := pg_temp.setup(v_user, 10000);
  v_proposal := pg_temp.propose(v_user, v_plan, pg_temp.options('APPLY'));
  PERFORM pg_temp.as_user(v_user);
  SET LOCAL ROLE authenticated;
  BEGIN
    INSERT INTO public.budget_plan_events (plan_id, user_id, event_type, proposal, accepted)
    VALUES (v_plan, v_user, 'PURCHASE_CONFIRMED', '[]', '[]');
    v_code := 'OK';
  EXCEPTION WHEN OTHERS THEN
    v_code := SQLSTATE;
  END;
  RESET ROLE;
  PERFORM pg_temp.check(v_code = '42501', 'a client cannot write an event');
  UPDATE public.daily_allocations SET amount = amount WHERE plan_id = v_plan AND day_index = 30;
  PERFORM pg_temp.check(pg_temp.confirm_error(v_user, v_proposal, 'APPLY',
      pg_temp.tap(v_user, v_proposal, 'APPLY'), gen_random_uuid()) = 'PT409',
    'a direct allocation write since the preview is a conflict');

  -- A plan row written elsewhere without a new version is seen the same way,
  -- and the refusal writes nothing.
  v_user := gen_random_uuid(); v_plan := pg_temp.setup(v_user, 10000);
  v_proposal := pg_temp.propose(v_user, v_plan, pg_temp.options('APPLY'));
  UPDATE public.budget_plans SET daily_allowance = daily_allowance WHERE id = v_plan;
  v_code := pg_temp.confirm_error(v_user, v_proposal, 'APPLY',
    pg_temp.tap(v_user, v_proposal, 'APPLY'), gen_random_uuid());
  PERFORM pg_temp.check(v_code = 'PT409' AND pg_temp.purchases(v_user) = 0
    AND (SELECT plan_version = 1 AND daily_allowance = 100000 AND status = 'ACTIVE'
           FROM public.budget_plans WHERE id = v_plan)
    AND (SELECT status FROM public.budget_plan_proposals WHERE id = v_proposal) = 'ACTIVE',
    'a plan write that keeps its version is a conflict that writes nothing');

  -- A plan version, an expiry, a cancel or a wallet that changed since.
  v_user := gen_random_uuid(); v_plan := pg_temp.setup(v_user, 10000);
  v_proposal := pg_temp.propose(v_user, v_plan, pg_temp.options('APPLY'));
  UPDATE public.budget_plan_proposals SET plan_version = 2 WHERE id = v_proposal;
  PERFORM pg_temp.check(pg_temp.confirm_error(v_user, v_proposal, 'APPLY',
      pg_temp.tap(v_user, v_proposal, 'APPLY'), gen_random_uuid()) = 'PT409',
    'another plan version is a conflict');

  v_user := gen_random_uuid(); v_plan := pg_temp.setup(v_user, 10000);
  v_proposal := pg_temp.propose(v_user, v_plan, pg_temp.options('APPLY'));
  UPDATE public.budget_plan_proposals
     SET created_at = now() - interval '1 hour', expires_at = now() - interval '1 minute'
   WHERE id = v_proposal;
  PERFORM pg_temp.check(pg_temp.confirm_error(v_user, v_proposal, 'APPLY',
      pg_temp.tap(v_user, v_proposal, 'APPLY'), gen_random_uuid()) = 'PT409',
    'an expired proposal is a conflict');

  v_user := gen_random_uuid(); v_plan := pg_temp.setup(v_user, 10000);
  v_proposal := pg_temp.propose(v_user, v_plan, pg_temp.options('APPLY'));
  PERFORM pg_temp.as_user(v_user);
  PERFORM public.cancel_budget_plan_proposal(v_proposal);
  PERFORM pg_temp.check(pg_temp.confirm_error(v_user, v_proposal, 'APPLY',
      pg_temp.tap(v_user, v_proposal, 'APPLY'), gen_random_uuid()) = 'PT409',
    'a cancelled proposal is a conflict');

  v_user := gen_random_uuid(); v_plan := pg_temp.setup(v_user, 10000);
  v_proposal := pg_temp.propose(v_user, v_plan, pg_temp.options('APPLY'));
  UPDATE public.accounts SET is_archived = true WHERE id = pg_temp.wallet(v_user);
  PERFORM pg_temp.check(pg_temp.confirm_error(v_user, v_proposal, 'APPLY',
      pg_temp.tap(v_user, v_proposal, 'APPLY'), gen_random_uuid()) = '22023',
    'a wallet archived since the preview is refused');

  -- A purchase proposal stored without a wallet is never applied.
  v_user := gen_random_uuid(); v_plan := pg_temp.setup(v_user, 10000);
  v_proposal := pg_temp.propose(v_user, v_plan, pg_temp.options('APPLY'));
  UPDATE public.budget_plan_proposals SET account_id = NULL WHERE id = v_proposal;
  v_code := pg_temp.confirm_error(v_user, v_proposal, 'APPLY',
    pg_temp.tap(v_user, v_proposal, 'APPLY'), gen_random_uuid());
  PERFORM pg_temp.check(v_code = '22023' AND pg_temp.purchases(v_user) = 0,
    'a proposal without a wallet is refused');

  -- The spend lands on the row of the proposal's day, as the cut does, even
  -- when an owner's write left its day_index out of step with its date.
  v_user := gen_random_uuid(); v_plan := pg_temp.setup(v_user, 10000);
  UPDATE public.daily_allocations SET day_index = 99
   WHERE plan_id = v_plan AND alloc_date = pg_temp.today() AND group_key = 'lifestyle';
  v_proposal := pg_temp.propose(v_user, v_plan, pg_temp.options('APPLY'));
  v_code := pg_temp.confirm_error(v_user, v_proposal, 'APPLY',
    pg_temp.tap(v_user, v_proposal, 'APPLY'), gen_random_uuid());
  PERFORM pg_temp.check(v_code = 'OK'
    AND (SELECT actual_spent FROM public.daily_allocations
          WHERE plan_id = v_plan AND alloc_date = pg_temp.today()
            AND group_key = 'lifestyle') = 1500000
    AND (SELECT sum(actual_spent) FROM public.daily_allocations WHERE plan_id = v_plan) = 1500000,
    'the spend follows the proposal''s date, not a day index');

  RAISE NOTICE 'Confirm proposal: refusal checks passed';
END;
$$;

-- Below the survival floor (100,000 = the initial daily allowance) nothing
-- is written without the user's tap on the floor chip. The proposal offers
-- the plain apply as well, which the backend never stores, so the floor
-- consent itself is what refuses it, not a missing option.
DO $$
DECLARE
  v_user constant uuid := gen_random_uuid();
  v_plan bigint;
  v_proposal uuid;
  v_before text;
BEGIN
  v_plan := pg_temp.setup(v_user, 100000);
  v_proposal := pg_temp.propose(v_user, v_plan,
    pg_temp.options('APPLY_BELOW_FLOOR') || jsonb_build_array(pg_temp.options('APPLY') -> 0),
    true);
  v_before := pg_temp.snapshot(v_user);

  PERFORM pg_temp.check(pg_temp.confirm_error(v_user, v_proposal, 'APPLY',
      pg_temp.tap(v_user, v_proposal, 'APPLY'), gen_random_uuid()) = '22023'
    AND pg_temp.snapshot(v_user) = v_before,
    'below the floor a tapped plain apply writes nothing');
  PERFORM pg_temp.check(pg_temp.confirm_error(v_user, v_proposal, 'APPLY_BELOW_FLOOR',
      pg_temp.message(v_user, 'Đã mua, ghi giao dịch và áp dụng dù dưới sàn sống'),
      gen_random_uuid()) = '22023'
    AND pg_temp.snapshot(v_user) = v_before,
    'the floor chip without its token writes nothing');
  PERFORM pg_temp.check(pg_temp.confirm_error(v_user, v_proposal, 'APPLY_BELOW_FLOOR',
      pg_temp.tap(v_user, v_proposal, 'APPLY'), gen_random_uuid()) = '22023'
    AND pg_temp.snapshot(v_user) = v_before,
    'the floor chip with the plain chip''s token writes nothing');
  PERFORM pg_temp.check(pg_temp.confirm_error(v_user, v_proposal, 'APPLY_BELOW_FLOOR',
      NULL, gen_random_uuid()) = '22023'
    AND pg_temp.snapshot(v_user) = v_before,
    'the floor chip without any message writes nothing');

  -- The tap on the floor chip is the consent, and it does write.
  PERFORM pg_temp.check(pg_temp.confirm_error(v_user, v_proposal, 'APPLY_BELOW_FLOOR',
      pg_temp.tap(v_user, v_proposal, 'APPLY_BELOW_FLOOR'), gen_random_uuid()) = 'OK'
    AND pg_temp.snapshot(v_user) <> v_before AND pg_temp.purchases(v_user) = 1,
    'the tapped floor chip applies');

  RAISE NOTICE 'Confirm proposal: floor consent checks passed';
END;
$$;

-- A < 0: a stored purchase of 2,700,000 against R = 2,600,000. The backend
-- never stores it (INFEASIBLE), so the database refuses it by its own A and
-- writes no allocation, negative or not.
DO $$
DECLARE
  v_user constant uuid := gen_random_uuid();
  v_plan bigint;
  v_proposal uuid;
  v_before text;
BEGIN
  v_plan := pg_temp.setup(v_user, 10000);
  v_proposal := pg_temp.propose(v_user, v_plan, pg_temp.options('APPLY_BELOW_FLOOR'), true, 2700000);
  v_before := pg_temp.snapshot(v_user);
  PERFORM pg_temp.check(pg_temp.confirm_reason(v_user, v_proposal, 'APPLY_BELOW_FLOOR',
      pg_temp.tap(v_user, v_proposal, 'APPLY_BELOW_FLOOR'), gen_random_uuid())
      = 'PT409 Khoản mua vượt số tiền còn lại, hãy xem lại.',
    'a purchase above R is refused for its negative A');
  PERFORM pg_temp.check(pg_temp.snapshot(v_user) = v_before
    AND NOT EXISTS (SELECT 1 FROM public.daily_allocations
                     WHERE plan_id = v_plan AND (amount < 0 OR actual_spent < 0)),
    'a negative A writes nothing and no negative allocation');

  RAISE NOTICE 'Confirm proposal: negative A checks passed';
END;
$$;

-- Envelope limits are monthly: public.budgets holds one limit per category
-- and month. The same 1,800,000 needs limit that B6 shows blocking the cut
-- in the plan's month blocks nothing in the month before or after it.
-- Seeded by the database, as the rest of the fixture.
DO $$
DECLARE
  v_month text;
  v_user uuid;
  v_plan bigint;
  v_proposal uuid;
  v_before text;
  v_code text;
BEGIN
  FOREACH v_month IN ARRAY ARRAY['plan', 'before', 'after'] LOOP
    v_user := gen_random_uuid(); v_plan := pg_temp.setup(v_user, 10000);
    INSERT INTO public.categories (user_id, name, pillar)
    VALUES (v_user, 'Thiết yếu', 'needs');
    INSERT INTO public.budgets (user_id, category_id, month_year, limit_amount)
    SELECT v_user, c.id,
           (date_trunc('month', pg_temp.today() - 4) + CASE v_month
              WHEN 'before' THEN interval '-1 month'
              WHEN 'after' THEN interval '1 month'
              ELSE interval '0' END)::date,
           1800000
      FROM public.categories c WHERE c.user_id = v_user AND c.name = 'Thiết yếu';
    v_proposal := pg_temp.propose(v_user, v_plan, pg_temp.options('APPLY'));
    v_before := pg_temp.snapshot(v_user);
    v_code := pg_temp.confirm_error(v_user, v_proposal, 'APPLY',
      pg_temp.tap(v_user, v_proposal, 'APPLY'), gen_random_uuid());
    IF v_month = 'plan' THEN
      PERFORM pg_temp.check(v_code = 'PT409' AND pg_temp.snapshot(v_user) = v_before,
        'a limit of the plan''s month blocks the cut and writes nothing');
    ELSE
      PERFORM pg_temp.check(v_code = 'OK' AND pg_temp.purchases(v_user) = 1
        AND (SELECT amount FROM public.daily_allocations
              WHERE plan_id = v_plan AND alloc_date = pg_temp.today()
                AND group_key = 'food') = 33846.15,
        format('a limit of the month %s the plan does not block the cut', v_month));
    END IF;
  END LOOP;

  RAISE NOTICE 'Confirm proposal: monthly envelope checks passed';
END;
$$;

ROLLBACK;
