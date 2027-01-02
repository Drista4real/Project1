-- Atomic accumulated balance sync (KZ-19), cash/bank type switching (KZ-24),
-- and idempotent discrepancy reconciliation without double-counting (KZ-26).
BEGIN;
SET LOCAL lock_timeout = '5s';

-- 1. Balance tracking, verification ref & discrepancy columns on linked_bank_accounts
ALTER TABLE public.linked_bank_accounts
  ADD COLUMN IF NOT EXISTS last_accumulated DECIMAL(15, 2),
  ADD COLUMN IF NOT EXISTS last_accumulated_at TIMESTAMPTZ,
  ADD COLUMN IF NOT EXISTS last_sepay_id BIGINT,
  ADD COLUMN IF NOT EXISTS discrepancy_amount DECIMAL(15, 2) NOT NULL DEFAULT 0,
  ADD COLUMN IF NOT EXISTS discrepancy_detected_at TIMESTAMPTZ,
  ADD COLUMN IF NOT EXISTS verification_ref TEXT;

-- Explicit bank-only preference (KZ-23 / ADR 0021).
ALTER TABLE public.profiles
  ADD COLUMN IF NOT EXISTS bank_only_mode BOOLEAN NOT NULL DEFAULT false;

-- 2. Reconciliation flag on transactions (explains missing transactions without
-- altering the bank wallet balance already set by accumulated).
ALTER TABLE public.transactions
  ADD COLUMN IF NOT EXISTS skip_balance_sync BOOLEAN NOT NULL DEFAULT false;

-- Tracks processed reconciliation requests so retries never duplicate entries.
CREATE TABLE IF NOT EXISTS public.bank_reconciliation_requests (
  user_id UUID NOT NULL REFERENCES auth.users(id) ON DELETE CASCADE,
  link_id BIGINT NOT NULL REFERENCES public.linked_bank_accounts(id) ON DELETE CASCADE,
  request_id TEXT NOT NULL,
  created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
  PRIMARY KEY (user_id, link_id, request_id)
);

ALTER TABLE public.bank_reconciliation_requests ENABLE ROW LEVEL SECURITY;
REVOKE ALL ON TABLE public.bank_reconciliation_requests FROM PUBLIC, anon, authenticated;

-- Shared delta helper to keep the balance trigger concise and free of duplicate branches.
CREATE OR REPLACE FUNCTION public._apply_transaction_balance_delta(
  p_tx public.transactions,
  p_sign INTEGER
)
RETURNS VOID
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = ''
AS $$
DECLARE
  v_delta DECIMAL(15, 2);
BEGIN
  IF COALESCE(p_tx.skip_balance_sync, false) THEN
    RETURN;
  END IF;

  v_delta := p_tx.amount * p_sign;

  IF p_tx.account_id IS NOT NULL THEN
    IF p_tx.transaction_type = 'income' THEN
      UPDATE public.accounts SET balance = balance + v_delta WHERE id = p_tx.account_id;
    ELSIF p_tx.transaction_type IN ('expense', 'transfer') THEN
      UPDATE public.accounts SET balance = balance - v_delta WHERE id = p_tx.account_id;
    END IF;
  END IF;

  IF p_tx.transaction_type = 'transfer' AND p_tx.to_account_id IS NOT NULL THEN
    UPDATE public.accounts SET balance = balance + v_delta WHERE id = p_tx.to_account_id;
  END IF;
END;
$$;

REVOKE ALL ON FUNCTION public._apply_transaction_balance_delta(public.transactions, INTEGER)
  FROM PUBLIC, anon, authenticated;
GRANT EXECUTE ON FUNCTION public._apply_transaction_balance_delta(public.transactions, INTEGER)
  TO service_role;

CREATE OR REPLACE FUNCTION public._refresh_profile_balance(p_user_id UUID)
RETURNS VOID
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = ''
AS $$
BEGIN
  UPDATE public.profiles
  SET current_balance = COALESCE((
    SELECT pg_catalog.sum(balance)
    FROM public.accounts
    WHERE user_id = p_user_id AND is_included_in_total = true
  ), 0.00)
  WHERE id = p_user_id;
END;
$$;

REVOKE ALL ON FUNCTION public._refresh_profile_balance(UUID)
  FROM PUBLIC, anon, authenticated;
GRANT EXECUTE ON FUNCTION public._refresh_profile_balance(UUID)
  TO service_role;

CREATE OR REPLACE FUNCTION public.update_account_and_profile_balance()
RETURNS TRIGGER
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = ''
AS $$
DECLARE
  v_user_id UUID;
BEGIN
  IF TG_OP = 'INSERT' THEN
    v_user_id := NEW.user_id;
    PERFORM public._apply_transaction_balance_delta(NEW, 1);
  ELSIF TG_OP = 'DELETE' THEN
    v_user_id := OLD.user_id;
    PERFORM public._apply_transaction_balance_delta(OLD, -1);
  ELSIF TG_OP = 'UPDATE' THEN
    v_user_id := NEW.user_id;
    PERFORM public._apply_transaction_balance_delta(OLD, -1);
    PERFORM public._apply_transaction_balance_delta(NEW, 1);
  END IF;

  PERFORM public._refresh_profile_balance(v_user_id);

  RETURN NULL;
END;
$$;

REVOKE EXECUTE ON FUNCTION public.update_account_and_profile_balance()
  FROM PUBLIC, anon;

-- 2b. Atomic RPC for link verification (ADR 0021): proves ownership and sets
--     the initial accumulated balance without recording an expense row.
CREATE OR REPLACE FUNCTION public.verify_sepay_link(
  p_link_id BIGINT,
  p_external_ref TEXT,
  p_sepay_id BIGINT,
  p_transaction_date TIMESTAMPTZ,
  p_accumulated DECIMAL(15, 2)
)
RETURNS TEXT
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = ''
AS $$
DECLARE
  v_link public.linked_bank_accounts%ROWTYPE;
BEGIN
  SELECT * INTO v_link
  FROM public.linked_bank_accounts
  WHERE id = p_link_id
  FOR UPDATE;

  IF NOT FOUND THEN
    RETURN 'ignored';
  END IF;

  IF v_link.verified_at IS NOT NULL THEN
    IF v_link.verification_ref = p_external_ref THEN
      RETURN 'duplicate';
    END IF;
    RETURN 'ignored';
  END IF;

  BEGIN
    UPDATE public.linked_bank_accounts
    SET
      verified_at = pg_catalog.now(),
      verification_ref = p_external_ref
    WHERE id = p_link_id;
  EXCEPTION WHEN unique_violation THEN
    RETURN 'conflict';
  END;

  IF p_accumulated IS NOT NULL AND p_accumulated > 0 THEN
    PERFORM 1 FROM public.accounts WHERE id = v_link.account_id FOR UPDATE;
    UPDATE public.accounts
    SET balance = p_accumulated
    WHERE id = v_link.account_id;
    PERFORM public._refresh_profile_balance(v_link.user_id);
    UPDATE public.linked_bank_accounts
    SET
      last_accumulated = p_accumulated,
      last_accumulated_at = p_transaction_date,
      last_sepay_id = p_sepay_id,
      discrepancy_amount = 0,
      discrepancy_detected_at = NULL
    WHERE id = p_link_id;
  END IF;

  RETURN 'verified';
END;
$$;

REVOKE ALL ON FUNCTION public.verify_sepay_link(
  BIGINT, TEXT, BIGINT, TIMESTAMPTZ, DECIMAL
) FROM PUBLIC, anon, authenticated;
GRANT EXECUTE ON FUNCTION public.verify_sepay_link(
  BIGINT, TEXT, BIGINT, TIMESTAMPTZ, DECIMAL
) TO service_role;

-- 3. Atomic RPC for KZ-19 (C4): insert transaction and apply accumulated balance
--    only when this webhook establishes a newer snapshot.
CREATE OR REPLACE FUNCTION public.record_sepay_transaction(
  p_link_id BIGINT,
  p_bank_account_id BIGINT,
  p_user_id UUID,
  p_account_id BIGINT,
  p_to_account_id BIGINT,
  p_category_id BIGINT,
  p_amount DECIMAL(15, 2),
  p_transaction_type TEXT,
  p_raw_description TEXT,
  p_clean_description TEXT,
  p_category_predicted TEXT,
  p_confidence_score NUMERIC(4, 3),
  p_is_verified BOOLEAN,
  p_transaction_date TIMESTAMPTZ,
  p_external_ref TEXT,
  p_sepay_id BIGINT,
  p_accumulated DECIMAL(15, 2)
)
RETURNS TABLE(transaction_id BIGINT, status TEXT)
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = ''
AS $$
DECLARE
  v_link public.linked_bank_accounts%ROWTYPE;
  v_tx_id BIGINT;
  v_prev_balance DECIMAL(15, 2);
  v_expected_balance DECIMAL(15, 2);
  v_diff DECIMAL(15, 2);
  v_late_delta DECIMAL(15, 2);
  v_new_diff DECIMAL(15, 2);
  v_covered_by_snapshot BOOLEAN;
  v_post_snapshot_delta DECIMAL(15, 2);
  v_target_balance DECIMAL(15, 2);
BEGIN
  SELECT * INTO v_link
  FROM public.linked_bank_accounts
  WHERE id = p_link_id
  FOR UPDATE;

  IF NOT FOUND THEN
    RETURN QUERY SELECT NULL::BIGINT, 'ignored'::TEXT;
    RETURN;
  END IF;

  IF v_link.verification_ref = p_external_ref OR EXISTS (
    SELECT 1 FROM public.transactions
    WHERE user_id = p_user_id
      AND (external_ref = p_external_ref OR counterpart_ref = p_external_ref)
  ) THEN
    RETURN QUERY SELECT NULL::BIGINT, 'duplicate'::TEXT;
    RETURN;
  END IF;

  SELECT balance INTO v_prev_balance
  FROM public.accounts
  WHERE id = p_bank_account_id
  FOR UPDATE;

  -- Snapshot timestamp/id advance only when a positive accumulated balance is recorded.
  v_covered_by_snapshot := (
    v_link.last_accumulated IS NOT NULL
    AND v_link.last_accumulated_at IS NOT NULL
    AND (
      p_transaction_date < v_link.last_accumulated_at
      OR (
        p_transaction_date = v_link.last_accumulated_at
        AND p_sepay_id <= COALESCE(v_link.last_sepay_id, 0)
      )
    )
  );

  INSERT INTO public.transactions (
    user_id, account_id, to_account_id, category_id, amount,
    transaction_type, raw_description, clean_description,
    category_predicted, confidence_score, is_verified,
    pillar, transaction_date, external_ref
  )
  VALUES (
    p_user_id, p_account_id, p_to_account_id, p_category_id, p_amount,
    p_transaction_type, p_raw_description, p_clean_description,
    p_category_predicted, p_confidence_score, p_is_verified,
    NULL, p_transaction_date, p_external_ref
  )
  RETURNING id INTO v_tx_id;

  IF v_covered_by_snapshot THEN
    -- Keep the newer snapshot balance untouched when an older webhook arrives late.
    UPDATE public.accounts
    SET balance = v_prev_balance
    WHERE id = p_bank_account_id;
    PERFORM public._refresh_profile_balance(p_user_id);

    v_late_delta := CASE
      WHEN p_transaction_type = 'income' OR p_to_account_id = p_bank_account_id THEN p_amount
      WHEN p_transaction_type = 'expense' OR p_account_id = p_bank_account_id THEN -p_amount
      ELSE 0
    END;

    IF COALESCE(v_link.discrepancy_amount, 0) <> 0 AND v_late_delta <> 0 THEN
      v_new_diff := COALESCE(v_link.discrepancy_amount, 0) - v_late_delta;
      UPDATE public.linked_bank_accounts
      SET
        discrepancy_amount = v_new_diff,
        discrepancy_detected_at = CASE
          WHEN v_new_diff = 0 THEN NULL
          ELSE v_link.discrepancy_detected_at
        END
      WHERE id = p_link_id;
    END IF;
  ELSIF p_accumulated IS NOT NULL AND p_accumulated > 0 THEN
    -- Establish this webhook as the newest valid snapshot and re-apply deltas
    -- from any already-stored newer SePay transactions (including same-second higher IDs).
    SELECT COALESCE(pg_catalog.sum(
      CASE
        WHEN t.transaction_type = 'income' OR t.to_account_id = p_bank_account_id THEN t.amount
        WHEN t.transaction_type = 'expense' OR t.account_id = p_bank_account_id THEN -t.amount
        ELSE 0
      END
    ), 0)
    INTO v_post_snapshot_delta
    FROM public.transactions t
    WHERE t.user_id = p_user_id
      AND t.id <> v_tx_id
      AND COALESCE(t.skip_balance_sync, false) = false
      AND (t.account_id = p_bank_account_id OR t.to_account_id = p_bank_account_id)
      AND t.external_ref LIKE 'sepay:%'
      AND (
        t.transaction_date > p_transaction_date
        OR (
          t.transaction_date = p_transaction_date
          AND GREATEST(
            COALESCE(pg_catalog.substring(t.external_ref, '^sepay:([0-9]+)$')::BIGINT, 0),
            COALESCE(pg_catalog.substring(t.counterpart_ref, '^sepay:([0-9]+)$')::BIGINT, 0)
          ) > p_sepay_id
        )
      );

    SELECT balance INTO v_expected_balance
    FROM public.accounts
    WHERE id = p_bank_account_id;

    v_target_balance := p_accumulated + v_post_snapshot_delta;
    v_diff := v_target_balance - COALESCE(v_expected_balance, 0);
    -- Preserve any unresolved prior discrepancy even when this webhook matches.
    v_new_diff := COALESCE(v_link.discrepancy_amount, 0) + v_diff;

    UPDATE public.accounts
    SET balance = v_target_balance
    WHERE id = p_bank_account_id;
    PERFORM public._refresh_profile_balance(p_user_id);

    UPDATE public.linked_bank_accounts
    SET
      last_accumulated = p_accumulated,
      last_accumulated_at = p_transaction_date,
      last_sepay_id = p_sepay_id,
      discrepancy_amount = v_new_diff,
      discrepancy_detected_at = CASE
        WHEN v_new_diff = 0 THEN NULL
        ELSE COALESCE(v_link.discrepancy_detected_at, pg_catalog.now())
      END
    WHERE id = p_link_id;
  END IF;

  RETURN QUERY SELECT v_tx_id, 'created'::TEXT;
END;
$$;

REVOKE ALL ON FUNCTION public.record_sepay_transaction(
  BIGINT, BIGINT, UUID, BIGINT, BIGINT, BIGINT, DECIMAL, TEXT, TEXT, TEXT,
  TEXT, NUMERIC, BOOLEAN, TIMESTAMPTZ, TEXT, BIGINT, DECIMAL
) FROM PUBLIC, anon, authenticated;
GRANT EXECUTE ON FUNCTION public.record_sepay_transaction(
  BIGINT, BIGINT, UUID, BIGINT, BIGINT, BIGINT, DECIMAL, TEXT, TEXT, TEXT,
  TEXT, NUMERIC, BOOLEAN, TIMESTAMPTZ, TEXT, BIGINT, DECIMAL
) TO service_role;

-- 4. Atomic idempotent RPC for KZ-26 (D4): insert missing reconciliation entries
--    and update discrepancy_amount in one transaction.
DROP FUNCTION IF EXISTS public.reconcile_bank_discrepancy(BIGINT, JSONB);
DROP FUNCTION IF EXISTS public.reconcile_bank_discrepancy(BIGINT, JSONB, TEXT);

CREATE OR REPLACE FUNCTION public.reconcile_bank_discrepancy(
  p_link_id BIGINT,
  p_entries JSONB,
  p_request_id TEXT
)
RETURNS public.linked_bank_accounts
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = ''
AS $$
DECLARE
  v_user_id UUID := auth.uid();
  v_link public.linked_bank_accounts%ROWTYPE;
  v_req_id TEXT;
  v_current_diff DECIMAL(15, 2);
  v_entry JSONB;
  v_amount DECIMAL(15, 2);
  v_type TEXT;
  v_desc TEXT;
  v_cat_id BIGINT;
  v_tx_date TIMESTAMPTZ;
  v_explained_delta DECIMAL(15, 2) := 0;
  v_remaining DECIMAL(15, 2);
  v_updated public.linked_bank_accounts%ROWTYPE;
BEGIN
  IF v_user_id IS NULL THEN
    RAISE EXCEPTION 'Unauthorized' USING ERRCODE = '42501';
  END IF;

  v_req_id := NULLIF(pg_catalog.btrim(COALESCE(p_request_id, '')), '');
  IF v_req_id IS NULL THEN
    RAISE EXCEPTION 'request_id is required' USING ERRCODE = '23514';
  END IF;

  SELECT * INTO v_link
  FROM public.linked_bank_accounts
  WHERE id = p_link_id AND user_id = v_user_id
  FOR UPDATE;

  IF NOT FOUND THEN
    RAISE EXCEPTION 'Linked bank account not found' USING ERRCODE = 'P0002';
  END IF;

  IF v_link.account_id IS NULL THEN
    RAISE EXCEPTION 'Linked bank account has no wallet' USING ERRCODE = '23514';
  END IF;

  IF EXISTS (
    SELECT 1 FROM public.bank_reconciliation_requests r
    WHERE r.user_id = v_user_id
      AND r.link_id = p_link_id
      AND r.request_id = v_req_id
  ) THEN
    RETURN v_link;
  END IF;

  v_current_diff := COALESCE(v_link.discrepancy_amount, 0);
  IF v_current_diff = 0 THEN
    RAISE EXCEPTION 'No unresolved discrepancy to reconcile' USING ERRCODE = '23514';
  END IF;

  IF p_entries IS NULL OR pg_catalog.jsonb_typeof(p_entries) <> 'array'
    OR pg_catalog.jsonb_array_length(p_entries) = 0 THEN
    RAISE EXCEPTION 'Provide at least one entry' USING ERRCODE = '23514';
  END IF;

  FOR v_entry IN SELECT * FROM pg_catalog.jsonb_array_elements(p_entries)
  LOOP
    v_amount := (v_entry->>'amount')::DECIMAL(15, 2);
    v_type := v_entry->>'transaction_type';
    v_desc := pg_catalog.btrim(COALESCE(v_entry->>'description', ''));
    v_cat_id := NULLIF(v_entry->>'category_id', '')::BIGINT;
    v_tx_date := COALESCE(
      NULLIF(v_entry->>'transaction_date', '')::TIMESTAMPTZ,
      pg_catalog.now()
    );

    IF v_amount IS NULL OR v_amount <= 0
      OR v_type NOT IN ('income', 'expense')
      OR v_desc = '' THEN
      RAISE EXCEPTION 'Invalid reconciliation entry' USING ERRCODE = '23514';
    END IF;

    INSERT INTO public.transactions (
      user_id, account_id, category_id, amount, transaction_type,
      raw_description, clean_description, is_verified,
      skip_balance_sync, transaction_date
    )
    VALUES (
      v_user_id, v_link.account_id, v_cat_id, v_amount, v_type,
      v_desc, v_desc, true,
      true, v_tx_date
    );

    IF v_type = 'income' THEN
      v_explained_delta := v_explained_delta + v_amount;
    ELSE
      v_explained_delta := v_explained_delta - v_amount;
    END IF;
  END LOOP;

  IF v_explained_delta = 0
    OR (v_current_diff > 0 AND (v_explained_delta <= 0 OR v_explained_delta > v_current_diff))
    OR (v_current_diff < 0 AND (v_explained_delta >= 0 OR v_explained_delta < v_current_diff)) THEN
    RAISE EXCEPTION 'Reconciliation entries exceed or oppose discrepancy'
      USING ERRCODE = '23514';
  END IF;

  INSERT INTO public.bank_reconciliation_requests (user_id, link_id, request_id)
  VALUES (v_user_id, p_link_id, v_req_id);

  v_remaining := v_current_diff - v_explained_delta;

  UPDATE public.linked_bank_accounts
  SET
    discrepancy_amount = v_remaining,
    discrepancy_detected_at = CASE
      WHEN v_remaining = 0 THEN NULL
      ELSE v_link.discrepancy_detected_at
    END
  WHERE id = p_link_id
  RETURNING * INTO v_updated;

  RETURN v_updated;
END;
$$;

REVOKE ALL ON FUNCTION public.reconcile_bank_discrepancy(BIGINT, JSONB, TEXT)
  FROM PUBLIC, anon;
GRANT EXECUTE ON FUNCTION public.reconcile_bank_discrepancy(BIGINT, JSONB, TEXT)
  TO authenticated, service_role;

-- 5. RPC for KZ-24 (D2): switch ONLY between bank expense and bank-to-cash ATM
--    transfer while keeping the bank wallet balance unchanged.
CREATE OR REPLACE FUNCTION public.switch_bank_transaction_type(
  p_transaction_id BIGINT,
  p_target_type TEXT,
  p_category_id BIGINT DEFAULT NULL
)
RETURNS public.transactions
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = ''
AS $$
DECLARE
  v_user_id UUID := auth.uid();
  v_tx public.transactions%ROWTYPE;
  v_cash_account_id BIGINT;
  v_cat_owner UUID;
  v_cat_income BOOLEAN;
  v_updated public.transactions%ROWTYPE;
BEGIN
  IF v_user_id IS NULL THEN
    RAISE EXCEPTION 'Unauthorized' USING ERRCODE = '42501';
  END IF;

  SELECT * INTO v_tx
  FROM public.transactions
  WHERE id = p_transaction_id AND user_id = v_user_id
  FOR UPDATE;

  IF NOT FOUND THEN
    RAISE EXCEPTION 'Transaction not found' USING ERRCODE = 'P0002';
  END IF;

  IF v_tx.external_ref IS NULL OR v_tx.external_ref NOT LIKE 'sepay:%' THEN
    RAISE EXCEPTION 'Only bank transactions can switch type' USING ERRCODE = '23514';
  END IF;

  IF v_tx.counterpart_ref IS NOT NULL THEN
    RAISE EXCEPTION 'Merged bank transfers cannot switch type' USING ERRCODE = '23514';
  END IF;

  IF v_tx.transaction_type NOT IN ('expense', 'transfer') THEN
    RAISE EXCEPTION 'Only expense or ATM transfer can switch type' USING ERRCODE = '23514';
  END IF;

  IF p_target_type NOT IN ('expense', 'transfer') OR p_target_type = v_tx.transaction_type THEN
    RAISE EXCEPTION 'Invalid target type' USING ERRCODE = '23514';
  END IF;

  IF NOT (
    EXISTS (
      SELECT 1 FROM public.accounts a
      WHERE a.id = v_tx.account_id
        AND a.user_id = v_user_id
        AND a.account_type = 'bank'
    )
    OR EXISTS (
      SELECT 1 FROM public.linked_bank_accounts l
      WHERE l.user_id = v_user_id
        AND l.account_id = v_tx.account_id
    )
  ) THEN
    RAISE EXCEPTION 'Cash deposits cannot switch to expense' USING ERRCODE = '23514';
  END IF;

  IF v_tx.transaction_type = 'transfer'
    AND NOT EXISTS (
      SELECT 1 FROM public.accounts a
      WHERE a.id = v_tx.to_account_id
        AND a.user_id = v_user_id
        AND a.account_type = 'cash'
    ) THEN
    RAISE EXCEPTION 'Only bank-to-cash ATM transfers can switch to expense'
      USING ERRCODE = '23514';
  END IF;

  IF p_target_type = 'transfer' THEN
    SELECT id INTO v_cash_account_id
    FROM public.accounts
    WHERE user_id = v_user_id AND account_type = 'cash' AND NOT is_archived
    ORDER BY id ASC
    LIMIT 1;

    IF v_cash_account_id IS NULL OR v_cash_account_id = v_tx.account_id THEN
      RAISE EXCEPTION 'Cash wallet not found' USING ERRCODE = '23514';
    END IF;

    UPDATE public.transactions
    SET
      transaction_type = 'transfer',
      to_account_id = v_cash_account_id,
      category_id = NULL,
      pillar = NULL,
      is_verified = true
    WHERE id = p_transaction_id
    RETURNING * INTO v_updated;
  ELSE
    IF p_category_id IS NULL THEN
      RAISE EXCEPTION 'Category is required for expense' USING ERRCODE = '23514';
    END IF;

    SELECT user_id, is_income INTO v_cat_owner, v_cat_income
    FROM public.categories
    WHERE id = p_category_id;

    IF NOT FOUND
      OR (v_cat_owner IS NOT NULL AND v_cat_owner <> v_user_id)
      OR v_cat_income THEN
      RAISE EXCEPTION 'Invalid expense category' USING ERRCODE = '23514';
    END IF;

    UPDATE public.transactions
    SET
      transaction_type = 'expense',
      to_account_id = NULL,
      category_id = p_category_id,
      pillar = NULL,
      is_verified = true
    WHERE id = p_transaction_id
    RETURNING * INTO v_updated;
  END IF;

  RETURN v_updated;
END;
$$;

REVOKE ALL ON FUNCTION public.switch_bank_transaction_type(BIGINT, TEXT, BIGINT)
  FROM PUBLIC, anon;
GRANT EXECUTE ON FUNCTION public.switch_bank_transaction_type(BIGINT, TEXT, BIGINT)
  TO authenticated;

COMMIT;
