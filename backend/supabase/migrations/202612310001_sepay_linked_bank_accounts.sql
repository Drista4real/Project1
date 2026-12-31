-- SePay bank linking and idempotent webhook ingestion.
--
-- Maps a bank account number (e.g. VietinBank) to a user's wallet (accounts.id)
-- so incoming SePay webhooks can attribute transfers, classify expenses with
-- PhoBERT, and mark low-confidence (< 0.8) rows with is_verified = false.
--
-- Safe to run again: IF NOT EXISTS, DROP POLICY IF EXISTS and REVOKE only.
BEGIN;
SET LOCAL lock_timeout = '5s';

CREATE TABLE IF NOT EXISTS public.linked_bank_accounts (
  id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  user_id UUID NOT NULL REFERENCES auth.users(id) ON DELETE CASCADE,
  account_id BIGINT NOT NULL REFERENCES public.accounts(id) ON DELETE CASCADE,
  bank_code TEXT NOT NULL,
  account_number TEXT NOT NULL,
  account_name TEXT,
  provider TEXT NOT NULL DEFAULT 'sepay',
  is_active BOOLEAN NOT NULL DEFAULT true,
  created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
  updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
  CONSTRAINT unique_linked_bank_account UNIQUE (provider, account_number)
);

CREATE INDEX IF NOT EXISTS idx_linked_bank_accounts_user_id
  ON public.linked_bank_accounts(user_id);
CREATE INDEX IF NOT EXISTS idx_linked_bank_accounts_account_id
  ON public.linked_bank_accounts(account_id);
CREATE INDEX IF NOT EXISTS idx_linked_bank_accounts_lookup
  ON public.linked_bank_accounts(provider, account_number)
  WHERE is_active = true;

DROP TRIGGER IF EXISTS trg_linked_bank_accounts_updated_at
  ON public.linked_bank_accounts;
CREATE TRIGGER trg_linked_bank_accounts_updated_at
  BEFORE UPDATE ON public.linked_bank_accounts
  FOR EACH ROW EXECUTE FUNCTION public.handle_updated_at();

ALTER TABLE public.linked_bank_accounts ENABLE ROW LEVEL SECURITY;

REVOKE ALL ON TABLE public.linked_bank_accounts FROM PUBLIC, anon;
REVOKE TRUNCATE, REFERENCES, TRIGGER, MAINTAIN
  ON TABLE public.linked_bank_accounts FROM authenticated;

DROP POLICY IF EXISTS "linked_bank_accounts_all_own"
  ON public.linked_bank_accounts;
CREATE POLICY "linked_bank_accounts_all_own"
  ON public.linked_bank_accounts FOR ALL
  USING ((SELECT auth.uid()) = user_id)
  WITH CHECK ((SELECT auth.uid()) = user_id);

-- Guard that a linked bank account references an account owned by the same user.
CREATE OR REPLACE FUNCTION public.guard_linked_bank_account_owner()
RETURNS trigger
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = ''
AS $$
DECLARE
  account_owner uuid;
BEGIN
  SELECT user_id INTO account_owner
  FROM public.accounts
  WHERE id = NEW.account_id FOR SHARE;
  IF NOT FOUND OR account_owner IS DISTINCT FROM NEW.user_id THEN
    RAISE EXCEPTION 'Invalid account reference' USING ERRCODE = '23514';
  END IF;
  RETURN NEW;
END;
$$;

REVOKE EXECUTE ON FUNCTION public.guard_linked_bank_account_owner()
  FROM PUBLIC, anon;

DROP TRIGGER IF EXISTS trg_guard_linked_bank_account_owner
  ON public.linked_bank_accounts;
CREATE TRIGGER trg_guard_linked_bank_account_owner
  BEFORE INSERT OR UPDATE ON public.linked_bank_accounts
  FOR EACH ROW EXECUTE FUNCTION public.guard_linked_bank_account_owner();

-- Idempotency key for bank webhook deliveries (e.g. 'sepay:123456').
ALTER TABLE public.transactions
  ADD COLUMN IF NOT EXISTS external_ref TEXT;

CREATE UNIQUE INDEX IF NOT EXISTS idx_transactions_external_ref
  ON public.transactions(external_ref)
  WHERE external_ref IS NOT NULL;

-- Fast lookup for unverified / "cần kiểm tra" transactions per user.
CREATE INDEX IF NOT EXISTS idx_transactions_needs_review
  ON public.transactions(user_id, transaction_date DESC)
  WHERE is_verified = false;

COMMIT;
