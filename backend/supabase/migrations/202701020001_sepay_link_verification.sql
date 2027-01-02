-- Fixes from the second review of the SePay webhook.
--
-- 1. Deliveries are deduplicated per user. Clients write their own rows in
--    public.transactions, so a global key let one user block another's.
-- 2. A link receives transactions only after the owner proves control of the
--    bank account: an outgoing transfer whose content holds the link's code.
--    Clients cannot write the code or verified_at. An unverified link does not
--    reserve the account number.
-- 3. The two sides of an internal transfer are both stored first, then merged
--    in one transaction by merge_sepay_transfer.
--
-- Safe to run again. Apply before deploying the API that reads verified_at.
BEGIN;
SET LOCAL lock_timeout = '5s';

-- 1. Idempotency per user --------------------------------------------------
-- counterpart_ref keeps the incoming side's key after a merge, so a repeated
-- delivery of that side is still recognised.
ALTER TABLE public.transactions
  ADD COLUMN IF NOT EXISTS counterpart_ref TEXT;

DROP INDEX IF EXISTS public.idx_transactions_external_ref;
CREATE UNIQUE INDEX IF NOT EXISTS idx_transactions_user_external_ref
  ON public.transactions(user_id, external_ref)
  WHERE external_ref IS NOT NULL;
CREATE UNIQUE INDEX IF NOT EXISTS idx_transactions_user_counterpart_ref
  ON public.transactions(user_id, counterpart_ref)
  WHERE counterpart_ref IS NOT NULL;

-- 2. Ownership verification ------------------------------------------------
ALTER TABLE public.linked_bank_accounts
  ADD COLUMN IF NOT EXISTS verification_code TEXT NOT NULL DEFAULT
    ('KKB' || upper(substr(replace(gen_random_uuid()::text, '-', ''), 1, 10))),
  ADD COLUMN IF NOT EXISTS verified_at TIMESTAMPTZ;

ALTER TABLE public.linked_bank_accounts
  DROP CONSTRAINT IF EXISTS unique_linked_bank_account;
DROP INDEX IF EXISTS public.idx_linked_bank_accounts_lookup;

-- The same number may exist at two banks (phone numbers), so the bank is part
-- of the key. Its spelling is normalised as in app/domain/sepay.py.
CREATE UNIQUE INDEX IF NOT EXISTS idx_linked_bank_accounts_verified
  ON public.linked_bank_accounts(
    provider,
    lower(regexp_replace(bank_code, '[^A-Za-z0-9]', '', 'g')),
    account_number
  )
  WHERE verified_at IS NOT NULL;
CREATE UNIQUE INDEX IF NOT EXISTS idx_linked_bank_accounts_user_number
  ON public.linked_bank_accounts(
    user_id,
    provider,
    lower(regexp_replace(bank_code, '[^A-Za-z0-9]', '', 'g')),
    account_number
  );
CREATE INDEX IF NOT EXISTS idx_linked_bank_accounts_number
  ON public.linked_bank_accounts(provider, account_number)
  WHERE is_active = true;

-- Explicit grants: new tables do not rely on Supabase's default privileges.
REVOKE ALL ON TABLE public.linked_bank_accounts FROM PUBLIC, anon, authenticated;
GRANT SELECT, DELETE ON TABLE public.linked_bank_accounts TO authenticated;
GRANT INSERT (user_id, account_id, bank_code, account_number, account_name)
  ON TABLE public.linked_bank_accounts TO authenticated;
GRANT UPDATE (account_id, account_name, is_active)
  ON TABLE public.linked_bank_accounts TO authenticated;
GRANT SELECT, INSERT, UPDATE, DELETE
  ON TABLE public.linked_bank_accounts TO service_role;

-- 3. Internal transfers ----------------------------------------------------
-- Turns the outgoing expense into a transfer and removes the incoming income.
-- Returns false when either side is gone or already merged.
CREATE OR REPLACE FUNCTION public.merge_sepay_transfer(
  p_user_id uuid,
  p_out_id bigint,
  p_in_id bigint,
  p_verified boolean
)
RETURNS boolean
LANGUAGE plpgsql
SECURITY INVOKER
SET search_path = ''
AS $$
DECLARE
  v_out public.transactions%ROWTYPE;
  v_in public.transactions%ROWTYPE;
BEGIN
  -- Always lock the outgoing side first: both webhooks may merge at once.
  SELECT * INTO v_out FROM public.transactions
  WHERE id = p_out_id AND user_id = p_user_id
    AND transaction_type = 'expense' AND external_ref IS NOT NULL
  FOR UPDATE;
  IF NOT FOUND THEN
    RETURN false;
  END IF;
  SELECT * INTO v_in FROM public.transactions
  WHERE id = p_in_id AND user_id = p_user_id
    AND transaction_type = 'income' AND external_ref IS NOT NULL
  FOR UPDATE;
  IF NOT FOUND
    OR v_in.amount <> v_out.amount
    OR v_in.account_id IS NULL
    OR v_out.account_id IS NULL
    OR v_in.account_id = v_out.account_id THEN
    RETURN false;
  END IF;

  DELETE FROM public.transactions WHERE id = v_in.id;
  UPDATE public.transactions
  SET transaction_type = 'transfer',
      to_account_id = v_in.account_id,
      category_id = NULL,
      category_predicted = NULL,
      confidence_score = CASE WHEN p_verified THEN 1.0 ELSE 0.0 END,
      pillar = NULL,
      fixed_expense_plan_id = NULL,
      is_verified = p_verified,
      counterpart_ref = v_in.external_ref
  WHERE id = v_out.id;
  RETURN true;
END;
$$;

REVOKE EXECUTE ON FUNCTION
  public.merge_sepay_transfer(uuid, bigint, bigint, boolean)
  FROM PUBLIC, anon, authenticated;
GRANT EXECUTE ON FUNCTION
  public.merge_sepay_transfer(uuid, bigint, bigint, boolean)
  TO service_role;

COMMIT;
