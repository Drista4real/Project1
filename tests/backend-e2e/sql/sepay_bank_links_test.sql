-- SePay links: clients cannot verify their own link or block another user's
-- deliveries, and the two sides of a transfer merge without changing totals.
BEGIN;
DO $$
DECLARE
  v_merge regprocedure :=
    'public.merge_sepay_transfer(uuid,bigint,bigint,boolean)'::regprocedure;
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
                                  'bank_code', 'account_number'] LOOP
    IF has_column_privilege('authenticated', 'public.linked_bank_accounts',
                            v_column, 'UPDATE') THEN
      RAISE EXCEPTION 'Clients can update linked_bank_accounts.%', v_column;
    END IF;
  END LOOP;
  IF has_column_privilege('authenticated', 'public.linked_bank_accounts', 'verified_at', 'INSERT')
     OR has_column_privilege('authenticated', 'public.linked_bank_accounts', 'verification_code', 'INSERT')
     OR NOT has_column_privilege('authenticated', 'public.linked_bank_accounts', 'account_number', 'INSERT')
     OR NOT has_column_privilege('authenticated', 'public.linked_bank_accounts', 'is_active', 'UPDATE')
     OR NOT has_table_privilege('authenticated', 'public.linked_bank_accounts', 'SELECT')
     OR NOT has_table_privilege('service_role', 'public.linked_bank_accounts', 'UPDATE') THEN
    RAISE EXCEPTION 'Unexpected linked_bank_accounts privileges';
  END IF;
  IF has_function_privilege('authenticated', v_merge, 'EXECUTE')
     OR has_function_privilege('anon', v_merge, 'EXECUTE')
     OR NOT has_function_privilege('service_role', v_merge, 'EXECUTE') THEN
    RAISE EXCEPTION 'Unexpected merge_sepay_transfer privileges';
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
END;
$$;
ROLLBACK;
