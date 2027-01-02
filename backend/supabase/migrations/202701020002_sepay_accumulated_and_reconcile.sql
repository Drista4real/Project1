-- Atomic accumulated balance sync (KZ-19), cash/bank type switching (KZ-24),
-- and discrepancy reconciliation without double-counting balance (KZ-26).
BEGIN;
SET LOCAL lock_timeout = '5s';

-- 1. Balance tracking & discrepancy columns on linked_bank_accounts
ALTER TABLE public.linked_bank_accounts
  ADD COLUMN IF NOT EXISTS last_accumulated DECIMAL(15, 2),
  ADD COLUMN IF NOT EXISTS last_accumulated_at TIMESTAMPTZ,
  ADD COLUMN IF NOT EXISTS last_sepay_id BIGINT,
  ADD COLUMN IF NOT EXISTS discrepancy_amount DECIMAL(15, 2) NOT NULL DEFAULT 0,
  ADD COLUMN IF NOT EXISTS discrepancy_detected_at TIMESTAMPTZ;

-- 2. Reconciliation flag on transactions (explains missing transactions without
-- altering the bank wallet balance already set by accumulated).
ALTER TABLE public.transactions
  ADD COLUMN IF NOT EXISTS skip_balance_sync BOOLEAN NOT NULL DEFAULT false;

CREATE OR REPLACE FUNCTION public.update_account_and_profile_balance()
RETURNS TRIGGER AS $$
DECLARE
  v_user_id UUID;
BEGIN
  IF TG_OP = 'INSERT' THEN
    v_user_id := NEW.user_id;
    IF NOT COALESCE(NEW.skip_balance_sync, false) THEN
      IF NEW.account_id IS NOT NULL THEN
        IF NEW.transaction_type = 'income' THEN
          UPDATE public.accounts SET balance = balance + NEW.amount WHERE id = NEW.account_id;
        ELSIF NEW.transaction_type IN ('expense', 'transfer') THEN
          UPDATE public.accounts SET balance = balance - NEW.amount WHERE id = NEW.account_id;
        END IF;
      END IF;
      IF NEW.transaction_type = 'transfer' AND NEW.to_account_id IS NOT NULL THEN
        UPDATE public.accounts SET balance = balance + NEW.amount WHERE id = NEW.to_account_id;
      END IF;
    END IF;

  ELSIF TG_OP = 'DELETE' THEN
    v_user_id := OLD.user_id;
    IF NOT COALESCE(OLD.skip_balance_sync, false) THEN
      IF OLD.account_id IS NOT NULL THEN
        IF OLD.transaction_type = 'income' THEN
          UPDATE public.accounts SET balance = balance - OLD.amount WHERE id = OLD.account_id;
        ELSIF OLD.transaction_type IN ('expense', 'transfer') THEN
          UPDATE public.accounts SET balance = balance + OLD.amount WHERE id = OLD.account_id;
        END IF;
      END IF;
      IF OLD.transaction_type = 'transfer' AND OLD.to_account_id IS NOT NULL THEN
        UPDATE public.accounts SET balance = balance - OLD.amount WHERE id = OLD.to_account_id;
      END IF;
    END IF;

  ELSIF TG_OP = 'UPDATE' THEN
    v_user_id := NEW.user_id;
    IF NOT COALESCE(OLD.skip_balance_sync, false) THEN
      IF OLD.account_id IS NOT NULL THEN
        IF OLD.transaction_type = 'income' THEN
          UPDATE public.accounts SET balance = balance - OLD.amount WHERE id = OLD.account_id;
        ELSIF OLD.transaction_type IN ('expense', 'transfer') THEN
          UPDATE public.accounts SET balance = balance + OLD.amount WHERE id = OLD.account_id;
        END IF;
      END IF;
      IF OLD.transaction_type = 'transfer' AND OLD.to_account_id IS NOT NULL THEN
        UPDATE public.accounts SET balance = balance - OLD.amount WHERE id = OLD.to_account_id;
      END IF;
    END IF;
    IF NOT COALESCE(NEW.skip_balance_sync, false) THEN
      IF NEW.account_id IS NOT NULL THEN
        IF NEW.transaction_type = 'income' THEN
          UPDATE public.accounts SET balance = balance + NEW.amount WHERE id = NEW.account_id;
        ELSIF NEW.transaction_type IN ('expense', 'transfer') THEN
          UPDATE public.accounts SET balance = balance - NEW.amount WHERE id = NEW.account_id;
        END IF;
      END IF;
      IF NEW.transaction_type = 'transfer' AND NEW.to_account_id IS NOT NULL THEN
        UPDATE public.accounts SET balance = balance + NEW.amount WHERE id = NEW.to_account_id;
      END IF;
    END IF;
  END IF;

  UPDATE public.profiles
  SET current_balance = COALESCE((
    SELECT pg_catalog.sum(balance)
    FROM public.accounts
    WHERE user_id = v_user_id AND is_included_in_total = true
  ), 0.00)
  WHERE id = v_user_id;

  RETURN NULL;
END;
$$ LANGUAGE plpgsql SECURITY DEFINER SET search_path = '';

-- 3. Atomic RPC for KZ-19 (C4): insert transaction and apply accumulated balance
--    only when this webhook is newer than the last recorded one.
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
  v_expected_balance DECIMAL(15, 2);
  v_diff DECIMAL(15, 2);
  v_is_newer BOOLEAN;
BEGIN
  SELECT * INTO v_link
  FROM public.linked_bank_accounts
  WHERE id = p_link_id
  FOR UPDATE;

  IF NOT FOUND THEN
    RETURN QUERY SELECT NULL::BIGINT, 'ignored'::TEXT;
    RETURN;
  END IF;

  IF EXISTS (
    SELECT 1 FROM public.transactions
    WHERE user_id = p_user_id
      AND (external_ref = p_external_ref OR counterpart_ref = p_external_ref)
  ) THEN
    RETURN QUERY SELECT NULL::BIGINT, 'duplicate'::TEXT;
    RETURN;
  END IF;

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

  v_is_newer := (
    v_link.last_accumulated_at IS NULL
    OR p_transaction_date > v_link.last_accumulated_at
    OR (
      p_transaction_date = v_link.last_accumulated_at
      AND p_sepay_id > COALESCE(v_link.last_sepay_id, 0)
    )
  );

  IF v_is_newer AND p_accumulated IS NOT NULL AND p_accumulated > 0 THEN
    SELECT balance INTO v_expected_balance
    FROM public.accounts
    WHERE id = p_bank_account_id
    FOR UPDATE;

    v_diff := p_accumulated - COALESCE(v_expected_balance, 0);

    UPDATE public.accounts
    SET balance = p_accumulated
    WHERE id = p_bank_account_id;

    UPDATE public.linked_bank_accounts
    SET
      last_accumulated = p_accumulated,
      last_accumulated_at = p_transaction_date,
      last_sepay_id = p_sepay_id,
      discrepancy_amount = CASE
        WHEN v_diff = 0 THEN 0
        ELSE COALESCE(discrepancy_amount, 0) + v_diff
      END,
      discrepancy_detected_at = CASE
        WHEN v_diff = 0 THEN NULL
        ELSE COALESCE(discrepancy_detected_at, pg_catalog.now())
      END
    WHERE id = p_link_id;
  ELSIF v_is_newer THEN
    UPDATE public.linked_bank_accounts
    SET
      last_accumulated_at = p_transaction_date,
      last_sepay_id = p_sepay_id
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

-- 4. RPC for KZ-24 (D2): switch a bank transaction between expense and transfer
--    while keeping the bank wallet balance unchanged.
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

  IF p_target_type NOT IN ('expense', 'transfer') THEN
    RAISE EXCEPTION 'Invalid target type' USING ERRCODE = '23514';
  END IF;

  IF p_target_type = 'transfer' THEN
    SELECT id INTO v_cash_account_id
    FROM public.accounts
    WHERE user_id = v_user_id AND account_type = 'cash' AND NOT is_archived
    ORDER BY id ASC
    LIMIT 1;

    IF v_cash_account_id IS NULL THEN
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
