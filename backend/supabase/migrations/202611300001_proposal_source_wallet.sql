-- Release blocker (e) of docs/large-purchase-rebalance: the source wallet of a
-- purchase proposal. ADR 0014 records the decisions.
--
-- * The wallet must be the caller's and not archived. An archived wallet is
--   refused, as the transaction API already refuses it.
-- * A fresh PURCHASE proposal with another wallet invalidates the earlier
--   ACTIVE PURCHASE proposals of the same plan: CANCELLED, or EXPIRED when
--   already past expires_at. It runs under the finance revision row lock the
--   function already takes, so proposals of one user are written one by one.
--   A proposal with the same wallet leaves them alone (ADR 0013), and a
--   replayed key invalidates nothing.
--
-- Same signature and grants as 202611290001; only the body changes.
-- Safe to run again. Rollback is a new forward migration.
BEGIN;

CREATE OR REPLACE FUNCTION public.create_budget_plan_proposal(
  p_kind                            text,
  p_plan_id                         bigint,
  p_plan_version                    int,
  p_source_revision                 bigint,
  p_local_date                      date,
  p_amount                          numeric,
  p_options                         jsonb,
  p_digest                          text,
  p_algorithm_version               text,
  p_floor_acknowledgement_required  boolean,
  p_idempotency_key                 uuid,
  p_request_fingerprint             text,
  p_account_id                      bigint DEFAULT NULL,
  p_category_id                     bigint DEFAULT NULL,
  p_group_key                       text DEFAULT NULL,
  p_description                     text DEFAULT NULL,
  p_chat_session_id                 bigint DEFAULT NULL
) RETURNS public.budget_plan_proposals
LANGUAGE plpgsql SECURITY DEFINER SET search_path = '' AS $$
DECLARE
  c_err_unauthenticated constant text := '42501';
  c_err_input           constant text := '22023';
  -- PT409, not 40001: PostgREST retries a serialization failure (ADR 0009).
  c_err_conflict        constant text := 'PT409';
  c_ttl                 constant interval := interval '10 minutes';
  c_zone                constant text := 'Asia/Ho_Chi_Minh';
  v_owner    uuid := auth.uid();
  v_today    date := (pg_catalog.now() AT TIME ZONE c_zone)::date;
  v_plan     public.budget_plans%ROWTYPE;
  v_revision bigint;
  v_row      public.budget_plan_proposals%ROWTYPE;
BEGIN
  IF v_owner IS NULL THEN
    RAISE EXCEPTION 'Authentication required' USING ERRCODE = c_err_unauthenticated;
  END IF;
  IF p_idempotency_key IS NULL OR p_request_fingerprint IS NULL THEN
    RAISE EXCEPTION 'Thiếu idempotency key.' USING ERRCODE = c_err_input;
  END IF;

  SELECT * INTO v_row FROM public.budget_plan_proposals
   WHERE user_id = v_owner AND idempotency_key = p_idempotency_key;
  IF NOT FOUND THEN
    SELECT * INTO v_plan FROM public.budget_plans
     WHERE id = p_plan_id AND user_id = v_owner
     FOR SHARE;
    IF NOT FOUND THEN
      RAISE EXCEPTION 'Kế hoạch không khả dụng.' USING ERRCODE = c_err_unauthenticated;
    END IF;
    IF v_plan.status NOT IN ('ACTIVE', 'REBALANCED') THEN
      RAISE EXCEPTION 'Kế hoạch không còn hiệu lực.' USING ERRCODE = c_err_conflict;
    END IF;
    IF v_plan.plan_version IS DISTINCT FROM p_plan_version THEN
      RAISE EXCEPTION 'Kế hoạch đã thay đổi, hãy tải lại.' USING ERRCODE = c_err_conflict;
    END IF;

    -- The revision row must exist to be locked: a user without one gets it
    -- at 0 first. A write committed before this lock raised the revision
    -- and is a conflict. A writer reaching its trigger after the lock waits
    -- for this commit; the proposal is then stored and goes stale when the
    -- writer commits, so the confirmation must refuse it by revision.
    INSERT INTO public.finance_revisions (user_id, revision)
    VALUES (v_owner, 0)
    ON CONFLICT (user_id) DO NOTHING;
    SELECT revision INTO v_revision FROM public.finance_revisions
     WHERE user_id = v_owner
     FOR UPDATE;
    IF v_revision IS DISTINCT FROM p_source_revision THEN
      RAISE EXCEPTION 'Dữ liệu tài chính đã thay đổi, hãy xem lại đề xuất.'
        USING ERRCODE = c_err_conflict;
    END IF;
    IF p_local_date IS DISTINCT FROM v_today THEN
      RAISE EXCEPTION 'Đã sang ngày mới, hãy xem lại đề xuất.' USING ERRCODE = c_err_conflict;
    END IF;

    IF p_account_id IS NOT NULL THEN
      -- FOR SHARE: the wallet cannot be archived before this row commits.
      PERFORM 1 FROM public.accounts a
       WHERE a.id = p_account_id AND a.user_id = v_owner AND NOT a.is_archived
       FOR SHARE;
      IF NOT FOUND THEN
        RAISE EXCEPTION 'Ví không hợp lệ.' USING ERRCODE = c_err_input;
      END IF;
    END IF;
    IF p_category_id IS NOT NULL AND NOT EXISTS (
      SELECT 1 FROM public.categories c
       WHERE c.id = p_category_id
         AND (c.user_id IS NULL OR c.user_id = v_owner)
         AND NOT c.is_income
    ) THEN
      RAISE EXCEPTION 'Danh mục không hợp lệ.' USING ERRCODE = c_err_input;
    END IF;
    IF p_chat_session_id IS NOT NULL AND NOT EXISTS (
      SELECT 1 FROM public.ai_chat_sessions s
       WHERE s.id = p_chat_session_id AND s.user_id = v_owner
    ) THEN
      RAISE EXCEPTION 'Phiên trò chuyện không hợp lệ.' USING ERRCODE = c_err_input;
    END IF;

    INSERT INTO public.budget_plan_proposals (
      user_id, plan_id, chat_session_id, kind, plan_version, source_revision,
      local_date, account_id, category_id, group_key, amount, description,
      options, digest, algorithm_version, floor_acknowledgement_required,
      expires_at, idempotency_key, request_fingerprint
    ) VALUES (
      v_owner, p_plan_id, p_chat_session_id, p_kind, p_plan_version, p_source_revision,
      v_today, p_account_id, p_category_id, p_group_key, p_amount, p_description,
      p_options, p_digest, p_algorithm_version,
      COALESCE(p_floor_acknowledgement_required, false),
      -- Ten minutes, and never past the end of the Vietnam day.
      LEAST(pg_catalog.now() + c_ttl, ((v_today + 1)::timestamp AT TIME ZONE c_zone)),
      p_idempotency_key, p_request_fingerprint
    )
    ON CONFLICT ON CONSTRAINT budget_plan_proposals_idempotency_unique DO NOTHING
    RETURNING * INTO v_row;
    IF FOUND THEN
      -- Another wallet makes the earlier purchase proposals of the plan void;
      -- a proposal without a wallet chose none and voids nothing.
      IF p_kind = 'PURCHASE' AND p_account_id IS NOT NULL THEN
        UPDATE public.budget_plan_proposals p
           SET status = CASE WHEN p.expires_at <= pg_catalog.now()
                             THEN 'EXPIRED' ELSE 'CANCELLED' END
         WHERE p.user_id = v_owner
           AND p.plan_id = p_plan_id
           AND p.kind = 'PURCHASE'
           AND p.status = 'ACTIVE'
           AND p.id <> v_row.id
           AND p.account_id IS DISTINCT FROM v_row.account_id;
      END IF;
      RETURN v_row;
    END IF;
    -- A concurrent call with the same key stored its row first.
    SELECT * INTO v_row FROM public.budget_plan_proposals
     WHERE user_id = v_owner AND idempotency_key = p_idempotency_key;
  END IF;

  -- A repeated key answers for the same request only, and never hands back
  -- an ACTIVE proposal past its expiry as if it were still valid.
  IF v_row.request_fingerprint IS DISTINCT FROM p_request_fingerprint THEN
    RAISE EXCEPTION 'Khóa đề xuất đã dùng cho yêu cầu khác.' USING ERRCODE = c_err_conflict;
  END IF;
  IF v_row.status = 'ACTIVE' AND v_row.expires_at <= pg_catalog.now() THEN
    RAISE EXCEPTION 'Đề xuất đã hết hạn, hãy xem lại.' USING ERRCODE = c_err_conflict;
  END IF;
  RETURN v_row;
END;
$$;

REVOKE ALL ON FUNCTION public.create_budget_plan_proposal(
  text, bigint, int, bigint, date, numeric, jsonb, text, text, boolean, uuid,
  text, bigint, bigint, text, text, bigint) FROM PUBLIC, anon;
GRANT EXECUTE ON FUNCTION public.create_budget_plan_proposal(
  text, bigint, int, bigint, date, numeric, jsonb, text, text, boolean, uuid,
  text, bigint, bigint, text, text, bigint) TO authenticated, service_role;

COMMIT;
