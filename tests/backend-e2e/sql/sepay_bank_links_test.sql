-- SePay links: clients cannot verify their own link or block another user's
-- deliveries, and the two sides of a transfer merge without changing totals.
BEGIN;
DO $$
DECLARE
  v_merge regprocedure :=
    'public.merge_sepay_transfer(uuid,bigint,bigint,boolean)'::regprocedure;
  v_verify regprocedure :=
    'public.verify_sepay_link(bigint,text,bigint,timestamptz,numeric)'::regprocedure;
  v_owner uuid := gen_random_uuid();
  v_other uuid := gen_random_uuid();
  v_bank_a bigint;
  v_bank_b bigint;
  v_other_wallet bigint;
  v_link bigint;
  v_other_link bigint;
  v_out bigint;
  v_in bigint;
  v_row public.transactions%ROWTYPE;
  v_column text;
BEGIN
  FOREACH v_column IN ARRAY ARRAY['verified_at', 'verification_code',
                                  'verification_ref', 'bank_code',
                                  'account_number'] LOOP
    IF has_column_privilege('authenticated', 'public.linked_bank_accounts',
                            v_column, 'UPDATE') THEN
      RAISE EXCEPTION 'Clients can update linked_bank_accounts.%', v_column;
    END IF;
  END LOOP;
  IF has_column_privilege('authenticated', 'public.linked_bank_accounts', 'verified_at', 'INSERT')
     OR has_column_privilege('authenticated', 'public.linked_bank_accounts', 'verification_code', 'INSERT')
     OR has_column_privilege('authenticated', 'public.linked_bank_accounts', 'verification_ref', 'INSERT')
     OR NOT has_column_privilege('authenticated', 'public.linked_bank_accounts', 'account_number', 'INSERT')
     OR NOT has_column_privilege('authenticated', 'public.linked_bank_accounts', 'is_active', 'UPDATE')
     OR NOT has_table_privilege('authenticated', 'public.linked_bank_accounts', 'SELECT')
     OR NOT has_table_privilege('service_role', 'public.linked_bank_accounts', 'UPDATE') THEN
    RAISE EXCEPTION 'Unexpected linked_bank_accounts privileges';
  END IF;
  IF has_function_privilege('authenticated', v_merge, 'EXECUTE')
     OR has_function_privilege('anon', v_merge, 'EXECUTE')
     OR NOT has_function_privilege('service_role', v_merge, 'EXECUTE')
     OR has_function_privilege('authenticated', v_verify, 'EXECUTE')
     OR has_function_privilege('anon', v_verify, 'EXECUTE')
     OR NOT has_function_privilege('service_role', v_verify, 'EXECUTE') THEN
    RAISE EXCEPTION 'Unexpected sepay RPC privileges';
  END IF;

  INSERT INTO auth.users (id, aud, role, is_anonymous) VALUES
    (v_owner, 'authenticated', 'authenticated', true),
    (v_other, 'authenticated', 'authenticated', true);
  INSERT INTO public.accounts (user_id, name, account_type, balance)
    VALUES (v_owner, 'Bank A', 'bank', 1000000) RETURNING id INTO v_bank_a;
  INSERT INTO public.accounts (user_id, name, account_type, balance)
    VALUES (v_owner, 'Bank B', 'bank', 0) RETURNING id INTO v_bank_b;
  INSERT INTO public.accounts (user_id, name, account_type, balance)
    VALUES (v_other, 'Bank', 'bank', 0) RETURNING id INTO v_other_wallet;

  -- An unverified claim does not reserve the number; only one can be verified.
  INSERT INTO public.linked_bank_accounts (user_id, account_id, bank_code, account_number)
    VALUES (v_other, v_other_wallet, 'vietin bank', '102870123456')
    RETURNING id INTO v_other_link;
  INSERT INTO public.linked_bank_accounts (user_id, account_id, bank_code, account_number)
    VALUES (v_owner, v_bank_a, 'VietinBank', '102870123456')
    RETURNING id INTO v_link;
  UPDATE public.linked_bank_accounts SET verified_at = now() WHERE id = v_link;
  BEGIN
    UPDATE public.linked_bank_accounts SET verified_at = now() WHERE id = v_other_link;
    RAISE EXCEPTION 'Two users verified the same bank account';
  EXCEPTION WHEN unique_violation THEN NULL;
  END;

  -- Another user's row with a guessed key does not block the real delivery.
  INSERT INTO public.transactions (user_id, account_id, amount, transaction_type, external_ref)
    VALUES (v_other, v_other_wallet, 1, 'income', 'sepay:1');
  INSERT INTO public.transactions (user_id, account_id, amount, transaction_type, external_ref)
    VALUES (v_owner, v_bank_a, 200000, 'expense', 'sepay:1') RETURNING id INTO v_out;
  INSERT INTO public.transactions (user_id, account_id, amount, transaction_type, external_ref)
    VALUES (v_owner, v_bank_b, 200000, 'income', 'sepay:2') RETURNING id INTO v_in;

  IF public.merge_sepay_transfer(v_other, v_out, v_in, true) THEN
    RAISE EXCEPTION 'Merged rows of another user';
  END IF;
  IF NOT public.merge_sepay_transfer(v_owner, v_out, v_in, false) THEN
    RAISE EXCEPTION 'The transfer was not merged';
  END IF;
  IF public.merge_sepay_transfer(v_owner, v_out, v_in, false) THEN
    RAISE EXCEPTION 'The transfer was merged twice';
  END IF;
  SELECT * INTO v_row FROM public.transactions WHERE id = v_out;
  IF v_row.transaction_type <> 'transfer'
     OR v_row.to_account_id IS DISTINCT FROM v_bank_b
     OR v_row.counterpart_ref IS DISTINCT FROM 'sepay:2'
     OR v_row.is_verified
     OR EXISTS (SELECT FROM public.transactions WHERE id = v_in) THEN
    RAISE EXCEPTION 'Unexpected merged transfer';
  END IF;
  IF (SELECT balance FROM public.accounts WHERE id = v_bank_a) <> 800000
     OR (SELECT balance FROM public.accounts WHERE id = v_bank_b) <> 200000 THEN
    RAISE EXCEPTION 'The merge changed wallet balances';
  END IF;

  -- Authenticate as v_owner for user-facing RPC checks.
  PERFORM set_config(
    'request.jwt.claims',
    json_build_object('sub', v_owner::text, 'role', 'authenticated')::text,
    true
  );

  DECLARE
    v_cash bigint;
    v_cat bigint;
    v_atm_tx bigint;
    v_deposit_tx bigint;
    v_bank_a_before numeric;
    v_bank_b_before numeric;
    v_rec public.linked_bank_accounts%ROWTYPE;
    v_cnt int;
    v_rec_wallet bigint;
    v_rec_link bigint;
    v_rec_res record;
    v_noacc_wallet bigint;
    v_noacc_link bigint;
    v_mixed_wallet bigint;
    v_mixed_link bigint;
    v_same_a_wallet bigint;
    v_same_a_link bigint;
    v_same_b_wallet bigint;
    v_same_b_link bigint;
    v_ver_wallet bigint;
    v_ver_link bigint;
    v_ver_status text;
    v_exp_total numeric;
    v_bank_only boolean;
    v_ord_a_user uuid := gen_random_uuid();
    v_ord_b_user uuid := gen_random_uuid();
    v_ord_a_wallet bigint;
    v_ord_b_wallet bigint;
    v_ord_a_link bigint;
    v_ord_b_link bigint;
  BEGIN
    SELECT id INTO v_cash
    FROM public.accounts
    WHERE user_id = v_owner AND account_type = 'cash'
    ORDER BY id ASC
    LIMIT 1;
    UPDATE public.accounts SET balance = 100000 WHERE id = v_cash;
    INSERT INTO public.categories (user_id, name, is_income, pillar)
      VALUES (v_owner, 'Ăn uống test', false, 'needs') RETURNING id INTO v_cat;

    -- P1: switching a merged bank-to-bank transfer to expense must be rejected
    -- and both bank balances must remain untouched.
    SELECT balance INTO v_bank_a_before FROM public.accounts WHERE id = v_bank_a;
    SELECT balance INTO v_bank_b_before FROM public.accounts WHERE id = v_bank_b;
    BEGIN
      PERFORM public.switch_bank_transaction_type(v_out, 'expense', v_cat);
      RAISE EXCEPTION 'Merged bank-to-bank transfer switched to expense';
    EXCEPTION WHEN check_violation THEN NULL;
    END;
    IF (SELECT balance FROM public.accounts WHERE id = v_bank_a) <> v_bank_a_before
       OR (SELECT balance FROM public.accounts WHERE id = v_bank_b) <> v_bank_b_before THEN
      RAISE EXCEPTION 'Rejected bank-to-bank switch modified balances';
    END IF;

    -- P1: switching a cash deposit (cash -> bank) to expense must be rejected.
    INSERT INTO public.transactions (
      user_id, account_id, to_account_id, amount, transaction_type, external_ref
    )
    VALUES (v_owner, v_cash, v_bank_a, 50000, 'transfer', 'sepay:deposit-1')
    RETURNING id INTO v_deposit_tx;
    SELECT balance INTO v_bank_a_before FROM public.accounts WHERE id = v_bank_a;
    BEGIN
      PERFORM public.switch_bank_transaction_type(v_deposit_tx, 'expense', v_cat);
      RAISE EXCEPTION 'Cash deposit switched to expense';
    EXCEPTION WHEN check_violation THEN NULL;
    END;
    IF (SELECT balance FROM public.accounts WHERE id = v_bank_a) <> v_bank_a_before THEN
      RAISE EXCEPTION 'Rejected cash deposit switch modified bank balance';
    END IF;

    -- Valid bank expense <-> bank-to-cash ATM transfer toggles cleanly twice.
    INSERT INTO public.transactions (
      user_id, account_id, category_id, amount, transaction_type, external_ref
    )
    VALUES (v_owner, v_bank_a, v_cat, 100000, 'expense', 'sepay:atm-1')
    RETURNING id INTO v_atm_tx;
    SELECT balance INTO v_bank_a_before FROM public.accounts WHERE id = v_bank_a;

    PERFORM public.switch_bank_transaction_type(v_atm_tx, 'transfer', NULL);
    IF (SELECT balance FROM public.accounts WHERE id = v_bank_a) <> v_bank_a_before
       OR (SELECT balance FROM public.accounts WHERE id = v_cash) <> 150000 THEN
      RAISE EXCEPTION 'Expense -> ATM transfer updated wrong balances';
    END IF;

    PERFORM public.switch_bank_transaction_type(v_atm_tx, 'expense', v_cat);
    IF (SELECT balance FROM public.accounts WHERE id = v_bank_a) <> v_bank_a_before
       OR (SELECT balance FROM public.accounts WHERE id = v_cash) <> 50000 THEN
      RAISE EXCEPTION 'ATM transfer -> expense updated wrong balances';
    END IF;

    -- P1: reconcile_bank_discrepancy rejects NULL or blank request_id before any write.
    UPDATE public.linked_bank_accounts
    SET discrepancy_amount = 100000, discrepancy_detected_at = now() - interval '2 hours'
    WHERE id = v_link;
    SELECT balance INTO v_bank_a_before FROM public.accounts WHERE id = v_bank_a;

    BEGIN
      PERFORM public.reconcile_bank_discrepancy(
        v_link,
        '[{"amount": 40000, "transaction_type": "income", "description": "Null req"}]'::jsonb,
        NULL
      );
      RAISE EXCEPTION 'NULL request_id succeeded';
    EXCEPTION WHEN check_violation THEN NULL;
    END;
    BEGIN
      PERFORM public.reconcile_bank_discrepancy(
        v_link,
        '[{"amount": 40000, "transaction_type": "income", "description": "Blank req"}]'::jsonb,
        '   '
      );
      RAISE EXCEPTION 'Blank request_id succeeded';
    EXCEPTION WHEN check_violation THEN NULL;
    END;
    IF EXISTS (
      SELECT 1 FROM public.transactions
      WHERE user_id = v_owner AND raw_description IN ('Null req', 'Blank req')
    ) OR (SELECT discrepancy_amount FROM public.linked_bank_accounts WHERE id = v_link) <> 100000 THEN
      RAISE EXCEPTION 'Rejected NULL/blank request_id modified state';
    END IF;

    -- Partial reconcile (+40,000 of +100,000), replayed with the same request_id.
    SELECT * INTO v_rec FROM public.reconcile_bank_discrepancy(
      v_link,
      '[{"amount": 40000, "transaction_type": "income", "description": "Missing part 1"}]'::jsonb,
      'req-part-1'
    );
    IF v_rec.discrepancy_amount <> 60000 THEN
      RAISE EXCEPTION 'Expected remaining discrepancy 60000, got %', v_rec.discrepancy_amount;
    END IF;
    SELECT * INTO v_rec FROM public.reconcile_bank_discrepancy(
      v_link,
      '[{"amount": 40000, "transaction_type": "income", "description": "Missing part 1"}]'::jsonb,
      'req-part-1'
    );
    SELECT count(*) INTO v_cnt FROM public.transactions
    WHERE user_id = v_owner AND raw_description = 'Missing part 1';
    IF v_cnt <> 1 OR v_rec.discrepancy_amount <> 60000 THEN
      RAISE EXCEPTION 'Replayed partial reconcile created duplicate row';
    END IF;

    -- Overshoot (+70,000 when only +60,000 remains) must fail without inserts.
    BEGIN
      PERFORM public.reconcile_bank_discrepancy(
        v_link,
        '[{"amount": 70000, "transaction_type": "income", "description": "Too much"}]'::jsonb,
        'req-overshoot'
      );
      RAISE EXCEPTION 'Overshooting reconcile succeeded';
    EXCEPTION WHEN check_violation THEN NULL;
    END;

    -- Complete remaining +60,000 -> discrepancy becomes 0, bank balance unchanged.
    SELECT * INTO v_rec FROM public.reconcile_bank_discrepancy(
      v_link,
      '[{"amount": 60000, "transaction_type": "income", "description": "Missing part 2"}]'::jsonb,
      'req-part-2'
    );
    IF v_rec.discrepancy_amount <> 0
       OR v_rec.discrepancy_detected_at IS NOT NULL
       OR (SELECT balance FROM public.accounts WHERE id = v_bank_a) <> v_bank_a_before THEN
      RAISE EXCEPTION 'Completed reconcile left unexpected state';
    END IF;

    -- New request_id after discrepancy is 0 must fail cleanly.
    BEGIN
      PERFORM public.reconcile_bank_discrepancy(
        v_link,
        '[{"amount": 100000, "transaction_type": "income", "description": "Duplicate after zero"}]'::jsonb,
        'req-after-zero'
      );
      RAISE EXCEPTION 'Reconcile after zero succeeded';
    EXCEPTION WHEN check_violation THEN NULL;
    END;

    -- P2: record_sepay_transaction late arrival, preserved discrepancy, and
    -- missing accumulated sequences.
    INSERT INTO public.accounts (user_id, name, account_type, balance)
      VALUES (v_owner, 'Rec Bank', 'bank', 1000000) RETURNING id INTO v_rec_wallet;
    INSERT INTO public.linked_bank_accounts (user_id, account_id, bank_code, account_number, verified_at)
      VALUES (v_owner, v_rec_wallet, 'VietinBank', '555000111222', now())
      RETURNING id INTO v_rec_link;

    -- Newer 15:00 webhook arrives before 14:00 (expected 950k, accumulated 900k -> -50k diff).
    SELECT * INTO v_rec_res FROM public.record_sepay_transaction(
      v_rec_link, v_rec_wallet, v_owner, v_rec_wallet, NULL, v_cat,
      50000, 'expense', 'Later tx', 'Later tx', 'Ăn uống', 0.95, true,
      '2027-01-02 15:00:00+00', 'sepay:r2', 200, 900000
    );
    IF (SELECT balance FROM public.accounts WHERE id = v_rec_wallet) <> 900000
       OR (SELECT discrepancy_amount FROM public.linked_bank_accounts WHERE id = v_rec_link) <> -50000 THEN
      RAISE EXCEPTION 'Expected 900k balance and -50k discrepancy';
    END IF;

    -- Matching 16:00 webhook (v_diff = 0) must preserve prior -50k discrepancy.
    PERFORM public.record_sepay_transaction(
      v_rec_link, v_rec_wallet, v_owner, v_rec_wallet, NULL, v_cat,
      10000, 'expense', 'Matching tx', 'Matching tx', 'Ăn uống', 0.95, true,
      '2027-01-02 16:00:00+00', 'sepay:r3', 201, 890000
    );
    IF (SELECT balance FROM public.accounts WHERE id = v_rec_wallet) <> 890000
       OR (SELECT discrepancy_amount FROM public.linked_bank_accounts WHERE id = v_rec_link) <> -50000 THEN
      RAISE EXCEPTION 'Matching webhook wiped prior discrepancy';
    END IF;

    -- Late 14:00 webhook (-50k) arrives -> keeps 890k balance and clears -50k diff to 0.
    PERFORM public.record_sepay_transaction(
      v_rec_link, v_rec_wallet, v_owner, v_rec_wallet, NULL, v_cat,
      50000, 'expense', 'Earlier tx', 'Earlier tx', 'Ăn uống', 0.95, true,
      '2027-01-02 14:00:00+00', 'sepay:r1', 199, 950000
    );
    IF (SELECT balance FROM public.accounts WHERE id = v_rec_wallet) <> 890000
       OR (SELECT discrepancy_amount FROM public.linked_bank_accounts WHERE id = v_rec_link) <> 0 THEN
      RAISE EXCEPTION 'Late webhook failed to restore balance or clear discrepancy';
    END IF;

    -- Pure missing accumulated (0/NULL), out of order: 1,000,000 - 20k - 30k = 950,000.
    INSERT INTO public.accounts (user_id, name, account_type, balance)
      VALUES (v_owner, 'NoAcc Bank', 'bank', 1000000) RETURNING id INTO v_noacc_wallet;
    INSERT INTO public.linked_bank_accounts (user_id, account_id, bank_code, account_number, verified_at)
      VALUES (v_owner, v_noacc_wallet, 'VietinBank', '555000333444', now())
      RETURNING id INTO v_noacc_link;
    PERFORM public.record_sepay_transaction(
      v_noacc_link, v_noacc_wallet, v_owner, v_noacc_wallet, NULL, v_cat,
      30000, 'expense', 'NoAcc late first', 'NoAcc late first', 'Ăn uống', 0.9, true,
      '2027-01-02 16:00:00+00', 'sepay:n2', 301, 0
    );
    PERFORM public.record_sepay_transaction(
      v_noacc_link, v_noacc_wallet, v_owner, v_noacc_wallet, NULL, v_cat,
      20000, 'expense', 'NoAcc earlier second', 'NoAcc earlier second', 'Ăn uống', 0.9, true,
      '2027-01-02 15:00:00+00', 'sepay:n1', 300, NULL
    );
    IF (SELECT balance FROM public.accounts WHERE id = v_noacc_wallet) <> 950000 THEN
      RAISE EXCEPTION 'Out-of-order missing accumulated produced wrong balance';
    END IF;

    -- Mixed: 14:00 acc=950k, then 16:00 acc=0 (-20k -> 930k), then late 15:00 acc=0 (-30k -> 900k).
    INSERT INTO public.accounts (user_id, name, account_type, balance)
      VALUES (v_owner, 'Mixed Bank', 'bank', 1000000) RETURNING id INTO v_mixed_wallet;
    INSERT INTO public.linked_bank_accounts (user_id, account_id, bank_code, account_number, verified_at)
      VALUES (v_owner, v_mixed_wallet, 'VietinBank', '555000555666', now())
      RETURNING id INTO v_mixed_link;
    PERFORM public.record_sepay_transaction(
      v_mixed_link, v_mixed_wallet, v_owner, v_mixed_wallet, NULL, v_cat,
      50000, 'expense', 'Mix 14', 'Mix 14', 'Ăn uống', 0.9, true,
      '2027-01-02 14:00:00+00', 'sepay:m1', 400, 950000
    );
    PERFORM public.record_sepay_transaction(
      v_mixed_link, v_mixed_wallet, v_owner, v_mixed_wallet, NULL, v_cat,
      20000, 'expense', 'Mix 16', 'Mix 16', 'Ăn uống', 0.9, true,
      '2027-01-02 16:00:00+00', 'sepay:m3', 402, 0
    );
    PERFORM public.record_sepay_transaction(
      v_mixed_link, v_mixed_wallet, v_owner, v_mixed_wallet, NULL, v_cat,
      30000, 'expense', 'Mix 15', 'Mix 15', 'Ăn uống', 0.9, true,
      '2027-01-02 15:00:00+00', 'sepay:m2', 401, NULL
    );
    IF (SELECT balance FROM public.accounts WHERE id = v_mixed_wallet) <> 900000 THEN
      RAISE EXCEPTION 'Mixed missing accumulated sequence produced wrong balance';
    END IF;

    -- P1: Same-second webhook ordering (ID 102 -20k no acc vs ID 101 -50k acc=950k).
    -- Both arrival orders must yield final balance 930,000 and discrepancy 0.
    INSERT INTO public.accounts (user_id, name, account_type, balance)
      VALUES (v_owner, 'SameSec A', 'bank', 1000000) RETURNING id INTO v_same_a_wallet;
    INSERT INTO public.linked_bank_accounts (user_id, account_id, bank_code, account_number, verified_at)
      VALUES (v_owner, v_same_a_wallet, 'VietinBank', '555000777111', now())
      RETURNING id INTO v_same_a_link;
    PERFORM public.record_sepay_transaction(
      v_same_a_link, v_same_a_wallet, v_owner, v_same_a_wallet, NULL, v_cat,
      20000, 'expense', 'SameSec 102', 'SameSec 102', 'Ăn uống', 0.9, true,
      '2027-01-02 10:00:00+00', 'sepay:102', 102, NULL
    );
    PERFORM public.record_sepay_transaction(
      v_same_a_link, v_same_a_wallet, v_owner, v_same_a_wallet, NULL, v_cat,
      50000, 'expense', 'SameSec 101', 'SameSec 101', 'Ăn uống', 0.9, true,
      '2027-01-02 10:00:00+00', 'sepay:101', 101, 950000
    );
    IF (SELECT balance FROM public.accounts WHERE id = v_same_a_wallet) <> 930000
       OR (SELECT discrepancy_amount FROM public.linked_bank_accounts WHERE id = v_same_a_link) <> 0 THEN
      RAISE EXCEPTION 'Same-second (102 then 101) produced wrong balance or fake discrepancy';
    END IF;

    INSERT INTO public.accounts (user_id, name, account_type, balance)
      VALUES (v_owner, 'SameSec B', 'bank', 1000000) RETURNING id INTO v_same_b_wallet;
    INSERT INTO public.linked_bank_accounts (user_id, account_id, bank_code, account_number, verified_at)
      VALUES (v_owner, v_same_b_wallet, 'VietinBank', '555000777222', now())
      RETURNING id INTO v_same_b_link;
    SELECT * INTO v_rec_res FROM public.record_sepay_transaction(
      v_same_b_link, v_same_b_wallet, v_owner, v_same_b_wallet, NULL, v_cat,
      50000, 'expense', 'SameSec 201b', 'SameSec 201b', 'Ăn uống', 0.9, true,
      '2027-01-02 10:00:00+00', 'sepay:201', 201, 950000
    );
    IF v_rec_res.status <> 'created' THEN
      RAISE EXCEPTION 'Expected created for sepay:201, got %', v_rec_res.status;
    END IF;
    SELECT * INTO v_rec_res FROM public.record_sepay_transaction(
      v_same_b_link, v_same_b_wallet, v_owner, v_same_b_wallet, NULL, v_cat,
      20000, 'expense', 'SameSec 202b', 'SameSec 202b', 'Ăn uống', 0.9, true,
      '2027-01-02 10:00:00+00', 'sepay:202', 202, NULL
    );
    IF v_rec_res.status <> 'created' THEN
      RAISE EXCEPTION 'Expected created for sepay:202, got %', v_rec_res.status;
    END IF;
    IF (SELECT balance FROM public.accounts WHERE id = v_same_b_wallet) <> 930000
       OR (SELECT discrepancy_amount FROM public.linked_bank_accounts WHERE id = v_same_b_link) <> 0 THEN
      RAISE EXCEPTION 'Same-second (201 then 202) produced wrong balance or fake discrepancy';
    END IF;

    -- P2: verify_sepay_link sets initial balance without creating an expense, even on replay.
    INSERT INTO public.accounts (user_id, name, account_type, balance)
      VALUES (v_owner, 'Verify Bank', 'bank', 0) RETURNING id INTO v_ver_wallet;
    INSERT INTO public.linked_bank_accounts (user_id, account_id, bank_code, account_number)
      VALUES (v_owner, v_ver_wallet, 'VietinBank', '555000888999')
      RETURNING id INTO v_ver_link;

    v_ver_status := public.verify_sepay_link(
      v_ver_link, 'sepay:500', 500, '2027-01-02 09:00:00+00', 5000000
    );
    IF v_ver_status <> 'verified' THEN
      RAISE EXCEPTION 'Expected verified, got %', v_ver_status;
    END IF;
    v_ver_status := public.verify_sepay_link(
      v_ver_link, 'sepay:500', 500, '2027-01-02 09:00:00+00', 5000000
    );
    IF v_ver_status <> 'duplicate' THEN
      RAISE EXCEPTION 'Expected duplicate on replay verify, got %', v_ver_status;
    END IF;
    SELECT * INTO v_rec_res FROM public.record_sepay_transaction(
      v_ver_link, v_ver_wallet, v_owner, v_ver_wallet, NULL, v_cat,
      10000, 'expense', 'Verify replay', 'Verify replay', 'Khác', 0.9, true,
      '2027-01-02 09:00:00+00', 'sepay:500', 500, 5000000
    );
    SELECT COALESCE(sum(amount), 0) INTO v_exp_total
    FROM public.transactions
    WHERE user_id = v_owner AND account_id = v_ver_wallet AND transaction_type = 'expense';
    IF v_rec_res.status <> 'duplicate'
       OR (SELECT balance FROM public.accounts WHERE id = v_ver_wallet) <> 5000000
       OR (SELECT discrepancy_amount FROM public.linked_bank_accounts WHERE id = v_ver_link) <> 0
       OR v_exp_total <> 0 THEN
      RAISE EXCEPTION 'Verification webhook created expense or wrong balance';
    END IF;

    -- P2: profiles.bank_only_mode exists, defaults false, updates cleanly, hidden from anon.
    SELECT bank_only_mode INTO v_bank_only FROM public.profiles WHERE id = v_owner;
    IF v_bank_only IS DISTINCT FROM false THEN
      RAISE EXCEPTION 'Expected bank_only_mode default false, got %', v_bank_only;
    END IF;
    UPDATE public.profiles SET bank_only_mode = true WHERE id = v_owner;
    SELECT bank_only_mode INTO v_bank_only FROM public.profiles WHERE id = v_owner;
    IF v_bank_only IS DISTINCT FROM true THEN
      RAISE EXCEPTION 'Expected bank_only_mode true after update';
    END IF;
    UPDATE public.profiles SET bank_only_mode = false WHERE id = v_owner;
    IF has_table_privilege('anon', 'public.profiles', 'SELECT')
       OR has_table_privilege('anon', 'public.profiles', 'UPDATE') THEN
      RAISE EXCEPTION 'anon must not access public.profiles';
    END IF;

    -- P1: Older SePay snapshot arriving after a newer delta-only tx (missing accumulated).
    -- Both arrival orders (102 -> 101 and 101 -> 102) must yield balance 880,000,
    -- total 880,000, discrepancy -50,000, and detected_at set.
    INSERT INTO auth.users (id, aud, role, is_anonymous) VALUES
      (v_ord_a_user, 'authenticated', 'authenticated', true),
      (v_ord_b_user, 'authenticated', 'authenticated', true);
    INSERT INTO public.accounts (user_id, name, account_type, balance)
      VALUES (v_ord_a_user, 'Order A Bank', 'bank', 1000000) RETURNING id INTO v_ord_a_wallet;
    INSERT INTO public.accounts (user_id, name, account_type, balance)
      VALUES (v_ord_b_user, 'Order B Bank', 'bank', 1000000) RETURNING id INTO v_ord_b_wallet;
    INSERT INTO public.linked_bank_accounts (user_id, account_id, bank_code, account_number, verified_at)
      VALUES (v_ord_a_user, v_ord_a_wallet, 'VietinBank', '555111222333', now())
      RETURNING id INTO v_ord_a_link;
    INSERT INTO public.linked_bank_accounts (user_id, account_id, bank_code, account_number, verified_at)
      VALUES (v_ord_b_user, v_ord_b_wallet, 'VietinBank', '555111222444', now())
      RETURNING id INTO v_ord_b_link;

    -- Order A: ID 102 (15:01, -20k, acc=NULL) arrives before ID 101 (15:00, -50k, acc=900k).
    SELECT * INTO v_rec_res FROM public.record_sepay_transaction(
      v_ord_a_link, v_ord_a_wallet, v_ord_a_user, v_ord_a_wallet, NULL, NULL,
      20000, 'expense', 'OrdA 102', 'OrdA 102', 'Ăn uống', 0.9, true,
      '2027-01-02 15:01:00+00', 'sepay:102', 102, NULL
    );
    IF v_rec_res.status <> 'created' THEN
      RAISE EXCEPTION 'Order A 102 failed: %', v_rec_res.status;
    END IF;
    SELECT * INTO v_rec_res FROM public.record_sepay_transaction(
      v_ord_a_link, v_ord_a_wallet, v_ord_a_user, v_ord_a_wallet, NULL, NULL,
      50000, 'expense', 'OrdA 101', 'OrdA 101', 'Ăn uống', 0.9, true,
      '2027-01-02 15:00:00+00', 'sepay:101', 101, 900000
    );
    IF v_rec_res.status <> 'created' THEN
      RAISE EXCEPTION 'Order A 101 failed: %', v_rec_res.status;
    END IF;
    SELECT * INTO v_rec FROM public.linked_bank_accounts WHERE id = v_ord_a_link;
    IF (SELECT balance FROM public.accounts WHERE id = v_ord_a_wallet) <> 880000
       OR (SELECT current_balance FROM public.profiles WHERE id = v_ord_a_user) <> 880000
       OR v_rec.discrepancy_amount <> -50000
       OR v_rec.discrepancy_detected_at IS NULL
       OR v_rec.last_accumulated <> 900000
       OR v_rec.last_sepay_id <> 101 THEN
      RAISE EXCEPTION 'Order A (102 -> 101) unexpected state: balance=%, total=%, diff=%, detected=%, last_acc=%, last_id=%',
        (SELECT balance FROM public.accounts WHERE id = v_ord_a_wallet),
        (SELECT current_balance FROM public.profiles WHERE id = v_ord_a_user),
        v_rec.discrepancy_amount,
        v_rec.discrepancy_detected_at,
        v_rec.last_accumulated,
        v_rec.last_sepay_id;
    END IF;

    -- Late ID 100 (14:59, -50k, acc=950k) resolves Order A discrepancy without changing balance.
    SELECT * INTO v_rec_res FROM public.record_sepay_transaction(
      v_ord_a_link, v_ord_a_wallet, v_ord_a_user, v_ord_a_wallet, NULL, NULL,
      50000, 'expense', 'OrdA 100', 'OrdA 100', 'Ăn uống', 0.9, true,
      '2027-01-02 14:59:00+00', 'sepay:100', 100, 950000
    );
    SELECT * INTO v_rec FROM public.linked_bank_accounts WHERE id = v_ord_a_link;
    IF v_rec_res.status <> 'created'
       OR (SELECT balance FROM public.accounts WHERE id = v_ord_a_wallet) <> 880000
       OR (SELECT current_balance FROM public.profiles WHERE id = v_ord_a_user) <> 880000
       OR v_rec.discrepancy_amount <> 0
       OR v_rec.discrepancy_detected_at IS NOT NULL THEN
      RAISE EXCEPTION 'Order A late 100 failed to clear discrepancy cleanly';
    END IF;

    -- Order B: ID 101 (15:00, -50k, acc=900k) arrives before ID 102 (15:01, -20k, acc=NULL).
    SELECT * INTO v_rec_res FROM public.record_sepay_transaction(
      v_ord_b_link, v_ord_b_wallet, v_ord_b_user, v_ord_b_wallet, NULL, NULL,
      50000, 'expense', 'OrdB 101', 'OrdB 101', 'Ăn uống', 0.9, true,
      '2027-01-02 15:00:00+00', 'sepay:101', 101, 900000
    );
    IF v_rec_res.status <> 'created' THEN
      RAISE EXCEPTION 'Order B 101 failed: %', v_rec_res.status;
    END IF;
    SELECT * INTO v_rec_res FROM public.record_sepay_transaction(
      v_ord_b_link, v_ord_b_wallet, v_ord_b_user, v_ord_b_wallet, NULL, NULL,
      20000, 'expense', 'OrdB 102', 'OrdB 102', 'Ăn uống', 0.9, true,
      '2027-01-02 15:01:00+00', 'sepay:102', 102, NULL
    );
    IF v_rec_res.status <> 'created' THEN
      RAISE EXCEPTION 'Order B 102 failed: %', v_rec_res.status;
    END IF;
    SELECT * INTO v_rec FROM public.linked_bank_accounts WHERE id = v_ord_b_link;
    IF (SELECT balance FROM public.accounts WHERE id = v_ord_b_wallet) <> 880000
       OR (SELECT current_balance FROM public.profiles WHERE id = v_ord_b_user) <> 880000
       OR v_rec.discrepancy_amount <> -50000
       OR v_rec.discrepancy_detected_at IS NULL
       OR v_rec.last_accumulated <> 900000
       OR v_rec.last_sepay_id <> 101 THEN
      RAISE EXCEPTION 'Order B (101 -> 102) unexpected state: balance=%, total=%, diff=%, detected=%, last_acc=%, last_id=%',
        (SELECT balance FROM public.accounts WHERE id = v_ord_b_wallet),
        (SELECT current_balance FROM public.profiles WHERE id = v_ord_b_user),
        v_rec.discrepancy_amount,
        v_rec.discrepancy_detected_at,
        v_rec.last_accumulated,
        v_rec.last_sepay_id;
    END IF;
  END;
END;
$$;
ROLLBACK;
