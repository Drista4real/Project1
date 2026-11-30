-- Release blocker (f) of docs/large-purchase-rebalance: a purchase is applied
-- only from a stored proposal the user tapped. ADR 0015 records the decisions.
--
-- * claim_budget_plan_proposal is the shared gate of every RPC that applies a
--   proposal: it locks the plan, the finance revision and the proposal, then
--   answers a replayed key and checks owner, status, TTL, day, plan version
--   and revision. Every conflict is PT409, never 40001 (ADR 0009). Clients
--   cannot call it; the RPC that applies a GOAL proposal (DAN-24) calls it.
-- * confirm_budget_plan_proposal applies a PURCHASE proposal. It takes the
--   proposal id, the option id and the id of the user's chat message that
--   carries the tapped chip, never a price or an allocation. The stored
--   options are untrusted (ADR 0013): R from E, today's groups, the envelope
--   floors and the cut are computed again here and must equal the option.
-- * budget_plan_events gains request_fingerprint, so a replayed key answers
--   only for the same request.
--
-- Safe to run again: ADD COLUMN IF NOT EXISTS, CREATE INDEX IF NOT EXISTS,
-- CREATE OR REPLACE, REVOKE and GRANT only. Rollback is a new forward
-- migration.
BEGIN;

ALTER TABLE public.budget_plan_events
  ADD COLUMN IF NOT EXISTS request_fingerprint TEXT
    CHECK (request_fingerprint ~ '^[0-9a-f]{64}$');

-- A replay is looked up by owner and key, whatever the plan.
CREATE INDEX IF NOT EXISTS idx_budget_plan_events_user_key
  ON public.budget_plan_events(user_id, idempotency_key);

-- ---------------------------------------------------------------------------
-- Shared gate: lock, replay, then check
-- ---------------------------------------------------------------------------
-- Every row a tracked write locks before its statement trigger reaches the
-- finance revision is locked here before the revision too, so a
-- confirmation and a write of the same user queue instead of deadlocking:
-- the plan (rebalance_plan locks it first), its allocation rows (a direct
-- allocation write), the proposal's wallet, category and the owner's
-- profile (a transaction write locks them in its guard and balance
-- triggers), then the revision row, then the proposal. Nothing is compared
-- before all of them are held, and the clock is read after the last wait:
-- checked_at is the moment the caller computes and writes at.
--
-- A key the owner already used returns its stored receipt when the
-- fingerprint matches, even past the TTL or after the proposal was applied,
-- and is PT409 otherwise. Without a receipt the proposal must be of p_kind,
-- ACTIVE, not past expires_at, of today's Vietnam day, on an open plan at the
-- same version, and read at the current revision.
CREATE OR REPLACE FUNCTION public.claim_budget_plan_proposal(
  p_proposal_id          uuid,
  p_kind                 text,
  p_idempotency_key      uuid,
  p_request_fingerprint  text,
  OUT proposal           public.budget_plan_proposals,
  OUT plan               public.budget_plans,
  OUT receipt            jsonb,
  OUT checked_at         timestamptz
)
LANGUAGE plpgsql SET search_path = '' AS $$
DECLARE
  c_err_unauthenticated constant text := '42501';
  c_err_input           constant text := '22023';
  -- PT409, not 40001: PostgREST retries a serialization failure (ADR 0009).
  c_err_conflict        constant text := 'PT409';
  c_zone                constant text := 'Asia/Ho_Chi_Minh';
  v_owner    uuid := auth.uid();
  v_plan_id  bigint;
  v_account  bigint;
  v_category bigint;
  v_revision bigint;
  v_event    public.budget_plan_events%ROWTYPE;
BEGIN
  IF v_owner IS NULL THEN
    RAISE EXCEPTION 'Authentication required' USING ERRCODE = c_err_unauthenticated;
  END IF;
  IF p_idempotency_key IS NULL OR p_request_fingerprint IS NULL THEN
    RAISE EXCEPTION 'Thiếu idempotency key.' USING ERRCODE = c_err_input;
  END IF;

  -- Only a status changes once a proposal is stored (and a wallet or
  -- category it names may be cleared), so these are read before the locks.
  SELECT p.plan_id, p.account_id, p.category_id
    INTO v_plan_id, v_account, v_category
    FROM public.budget_plan_proposals p
   WHERE p.id = p_proposal_id AND p.user_id = v_owner;
  IF NOT FOUND THEN
    RAISE EXCEPTION 'Đề xuất không khả dụng.' USING ERRCODE = c_err_unauthenticated;
  END IF;
  SELECT * INTO plan FROM public.budget_plans b
   WHERE b.id = v_plan_id AND b.user_id = v_owner
   FOR UPDATE;
  IF NOT FOUND THEN
    RAISE EXCEPTION 'Kế hoạch không khả dụng.' USING ERRCODE = c_err_unauthenticated;
  END IF;
  PERFORM 1 FROM public.daily_allocations a
   WHERE a.plan_id = v_plan_id
   ORDER BY a.id
   FOR UPDATE;
  PERFORM 1 FROM public.accounts a
   WHERE a.id = v_account AND a.user_id = v_owner
   FOR UPDATE;
  PERFORM 1 FROM public.categories c
   WHERE c.id = v_category
   FOR SHARE;
  PERFORM 1 FROM public.profiles pr
   WHERE pr.id = v_owner
   FOR UPDATE;
  INSERT INTO public.finance_revisions (user_id, revision)
  VALUES (v_owner, 0)
  ON CONFLICT (user_id) DO NOTHING;
  SELECT f.revision INTO v_revision FROM public.finance_revisions f
   WHERE f.user_id = v_owner
   FOR UPDATE;
  SELECT * INTO proposal FROM public.budget_plan_proposals p
   WHERE p.id = p_proposal_id AND p.user_id = v_owner
   FOR UPDATE;
  -- now() is the start of the transaction, before any lock wait.
  checked_at := pg_catalog.clock_timestamp();

  -- Under the revision lock, so two calls with one key see each other.
  SELECT * INTO v_event FROM public.budget_plan_events e
   WHERE e.user_id = v_owner AND e.idempotency_key = p_idempotency_key
   ORDER BY e.id
   LIMIT 1;
  IF FOUND THEN
    IF v_event.request_fingerprint IS DISTINCT FROM p_request_fingerprint THEN
      RAISE EXCEPTION 'Khóa xác nhận đã dùng cho yêu cầu khác.' USING ERRCODE = c_err_conflict;
    END IF;
    receipt := COALESCE(v_event.result, '{}'::jsonb);
    RETURN;
  END IF;

  IF proposal.kind IS DISTINCT FROM p_kind THEN
    RAISE EXCEPTION 'Đề xuất không thuộc loại này.' USING ERRCODE = c_err_input;
  END IF;
  -- B1: an applied proposal is never applied again, whatever the key.
  IF proposal.status = 'APPLIED' THEN
    RAISE EXCEPTION 'Đề xuất đã được áp dụng.' USING ERRCODE = c_err_conflict;
  END IF;
  IF proposal.status = 'CANCELLED' THEN
    RAISE EXCEPTION 'Đề xuất đã bị hủy, hãy xem lại phương án.' USING ERRCODE = c_err_conflict;
  END IF;
  IF proposal.status <> 'ACTIVE' OR proposal.expires_at <= checked_at THEN
    RAISE EXCEPTION 'Đề xuất đã hết hạn, hãy xem lại phương án.' USING ERRCODE = c_err_conflict;
  END IF;
  IF proposal.local_date IS DISTINCT FROM (checked_at AT TIME ZONE c_zone)::date THEN
    RAISE EXCEPTION 'Đã sang ngày mới, hãy xem lại phương án.' USING ERRCODE = c_err_conflict;
  END IF;
  IF plan.status NOT IN ('ACTIVE', 'REBALANCED')
     OR plan.plan_version IS DISTINCT FROM proposal.plan_version THEN
    RAISE EXCEPTION 'Kế hoạch đã thay đổi, hãy xem lại phương án.' USING ERRCODE = c_err_conflict;
  END IF;
  -- B18: a direct write to a tracked table since the preview raised it.
  IF v_revision IS DISTINCT FROM proposal.source_revision THEN
    RAISE EXCEPTION 'Dữ liệu tài chính đã thay đổi, hãy xem lại phương án.'
      USING ERRCODE = c_err_conflict;
  END IF;
END;
$$;

-- Only the applying RPCs, which run as the owner of this function, call it.
REVOKE ALL ON FUNCTION public.claim_budget_plan_proposal(uuid, text, uuid, text)
  FROM PUBLIC, anon, authenticated;
GRANT EXECUTE ON FUNCTION public.claim_budget_plan_proposal(uuid, text, uuid, text)
  TO service_role;

-- ---------------------------------------------------------------------------
-- Apply a purchase proposal
-- ---------------------------------------------------------------------------
-- The cut is propose_rebalance of app/domain/budget_plan.py step for step,
-- with ROUND (half away from zero) for quantize_money: groups in group_key
-- order, pillar floors from the category limits of the plan's month, each
-- floor spread over its pillar's groups by their share, pillars cut in the
-- order wants, culture, unexpected, needs. A cut that differs from the stored
-- option, or that the engine would refuse, is PT409: the user saw something
-- else and must preview again.
CREATE OR REPLACE FUNCTION public.confirm_budget_plan_proposal(
  p_proposal_id              uuid,
  p_option_id                text,
  p_confirmation_message_id  bigint,
  p_idempotency_key          uuid
) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path = '' AS $$
DECLARE
  c_err_input     constant text := '22023';
  c_err_conflict  constant text := 'PT409';
  c_zone          constant text := 'Asia/Ho_Chi_Minh';
  c_apply         constant text := 'APPLY';
  c_apply_below   constant text := 'APPLY_BELOW_FLOOR';
  c_amount        constant text := '^-?[0-9]+(\.[0-9]+)?$';
  c_refused_cut   constant text :=
    'Không còn cắt được mà vẫn giữ hạn mức danh mục, hãy xem lại.';
  v_owner      uuid := auth.uid();
  v_fingerprint text;
  v_claim      record;
  v_proposal   public.budget_plan_proposals%ROWTYPE;
  v_plan       public.budget_plans%ROWTYPE;
  v_option     jsonb;
  v_message    record;
  v_day        date;
  v_day_index  int;
  v_n          int;
  v_start      timestamptz;
  v_end        timestamptz;
  v_total      numeric;
  v_marked     numeric;
  v_available  numeric;
  v_keys       text[];
  v_pillars    text[];
  v_current    numeric[];
  v_proposed   numeric[];
  v_gfloor     numeric[] := ARRAY[0, 0, 0]::numeric[];
  v_current_total numeric := 0;
  v_target     numeric;
  v_cut        numeric;
  v_pillar     text;
  v_members    int[];
  v_floor      numeric;
  v_member_total numeric;
  v_allocated  numeric;
  v_reducible  numeric;
  v_take       numeric;
  v_removed    numeric;
  v_share      numeric;
  v_i          int;
  v_k          int;
  v_daily_after numeric := 0;
  v_unallocated numeric;
  v_floors     jsonb;
  v_warnings   jsonb := '[]'::jsonb;
  v_allocations jsonb := '[]'::jsonb;
  v_before     jsonb := '{}'::jsonb;
  v_after      jsonb := '{}'::jsonb;
  v_pillar_before jsonb := '{}'::jsonb;
  v_pillar_after  jsonb := '{}'::jsonb;
  v_transaction_id bigint;
  v_event_id   bigint;
  v_result     jsonb;
BEGIN
  IF p_option_id IS NULL OR p_option_id NOT IN (c_apply, c_apply_below) THEN
    RAISE EXCEPTION 'Lựa chọn không áp dụng được.' USING ERRCODE = c_err_input;
  END IF;

  -- The request's content is one proposal and one option. The evidence is
  -- left out, so tapping the same chip again replays instead of conflicting.
  v_fingerprint := pg_catalog.encode(pg_catalog.sha256(pg_catalog.convert_to(
    'PURCHASE|' || p_proposal_id::text || '|' || p_option_id, 'UTF8')), 'hex');
  SELECT * INTO v_claim FROM public.claim_budget_plan_proposal(
    p_proposal_id, 'PURCHASE', p_idempotency_key, v_fingerprint);
  IF v_claim.receipt IS NOT NULL THEN
    RETURN v_claim.receipt;
  END IF;
  v_proposal := v_claim.proposal;
  v_plan := v_claim.plan;

  -- Evidence of the tap: the user's own message, written after the proposal,
  -- carries the token of the chip. The server passes its id, never the model.
  SELECT m.session_id, m.content, m.created_at INTO v_message
    FROM public.ai_chat_messages m
    JOIN public.ai_chat_sessions s ON s.id = m.session_id
   WHERE m.id = p_confirmation_message_id
     AND s.user_id = v_owner
     AND m.sender = 'user';
  IF NOT FOUND
     OR v_message.created_at < v_proposal.created_at
     OR pg_catalog.strpos(v_message.content,
          '(mã đề xuất ' || v_proposal.id::text || '/' || p_option_id || ')') = 0
     OR (v_proposal.chat_session_id IS NOT NULL
         AND v_message.session_id IS DISTINCT FROM v_proposal.chat_session_id) THEN
    RAISE EXCEPTION 'Hãy bấm lựa chọn của đề xuất để xác nhận.' USING ERRCODE = c_err_input;
  END IF;

  SELECT o INTO v_option FROM pg_catalog.jsonb_array_elements(v_proposal.options) o
   WHERE o ->> 'option_id' = p_option_id AND o ->> 'action' = c_apply
   LIMIT 1;
  IF v_option IS NULL THEN
    RAISE EXCEPTION 'Lựa chọn không thuộc đề xuất này.' USING ERRCODE = c_err_input;
  END IF;
  -- Below the floor only the chip that names the floor is consent.
  IF v_proposal.floor_acknowledgement_required IS DISTINCT FROM (p_option_id = c_apply_below) THEN
    RAISE EXCEPTION 'Cần xác nhận cảnh báo dưới sàn sống bằng đúng lựa chọn.'
      USING ERRCODE = c_err_input;
  END IF;

  -- ---- R = B_spendable - E at the claim's moment, on the proposal's day ----
  v_day := v_proposal.local_date;
  v_day_index := (v_day - v_plan.start_date) + 1;
  IF v_day_index < 1 OR v_day_index > v_plan.duration_days THEN
    RAISE EXCEPTION 'Đề xuất không còn khớp kế hoạch, hãy xem lại.' USING ERRCODE = c_err_conflict;
  END IF;
  v_n := v_plan.duration_days - v_day_index + 1;
  v_start := v_plan.start_date::timestamp AT TIME ZONE c_zone;
  v_end := GREATEST(v_start, LEAST(v_claim.checked_at,
    (v_plan.start_date + v_plan.duration_days)::timestamp AT TIME ZONE c_zone));
  SELECT COALESCE(SUM(t.amount), 0),
         COALESCE(SUM(t.amount) FILTER (WHERE t.fixed_expense_plan_id = v_plan.id), 0)
    INTO v_total, v_marked
    FROM public.transactions t
   WHERE t.user_id = v_owner
     AND t.transaction_type = 'expense'
     AND t.transaction_date >= v_start
     AND t.transaction_date < v_end;
  -- A = R - P with E = total - min(M, fixed_expenses), never clamped.
  v_available := v_plan.spendable_budget
    - (v_total - LEAST(v_marked, v_plan.fixed_expenses)) - v_proposal.amount;
  IF (v_available < COALESCE(v_plan.survival_floor, 0) * v_n)
     IS DISTINCT FROM v_proposal.floor_acknowledgement_required THEN
    RAISE EXCEPTION 'Mức sàn sống đã thay đổi, hãy xem lại phương án.' USING ERRCODE = c_err_conflict;
  END IF;
  IF v_available < 0 THEN
    RAISE EXCEPTION 'Khoản mua vượt số tiền còn lại, hãy xem lại.' USING ERRCODE = c_err_conflict;
  END IF;

  -- ---- today's groups, the engine's pillar of each ---------------------------
  SELECT pg_catalog.array_agg(a.group_key ORDER BY a.group_key),
         pg_catalog.array_agg(CASE a.group_key WHEN 'lifestyle' THEN 'wants' ELSE 'needs' END
                              ORDER BY a.group_key),
         pg_catalog.array_agg(a.amount ORDER BY a.group_key)
    INTO v_keys, v_pillars, v_current
    FROM public.daily_allocations a
   WHERE a.plan_id = v_plan.id
     AND a.alloc_date = v_day
     AND a.group_key IN ('food', 'transport', 'lifestyle');
  IF COALESCE(pg_catalog.cardinality(v_keys), 0) <> 3 THEN
    RAISE EXCEPTION 'Kế hoạch thiếu phân bổ hôm nay, hãy xem lại.' USING ERRCODE = c_err_conflict;
  END IF;
  v_proposed := v_current;
  FOR v_i IN 1..3 LOOP
    v_current_total := v_current_total + v_current[v_i];
  END LOOP;
  IF v_available < v_current_total * v_n THEN
    -- A cut the rule asks for removes at least a cent.
    v_target := LEAST(ROUND(v_available / v_n, 2), v_current_total - 0.01);
  ELSE
    v_target := v_current_total;
  END IF;

  -- ---- envelope floors (B6): category limits of the plan's month -------------
  SELECT COALESCE(pg_catalog.jsonb_object_agg(f.pillar, ROUND(f.total / v_plan.duration_days, 2)),
                  '{}'::jsonb)
    INTO v_floors
    FROM (
      SELECT c.pillar, SUM(b.limit_amount) AS total
        FROM public.budgets b
        JOIN public.categories c ON c.id = b.category_id
       WHERE b.user_id = v_owner
         AND b.month_year = v_plan.start_date - (EXTRACT(DAY FROM v_plan.start_date)::int - 1)
         AND c.pillar IN ('needs', 'wants', 'culture', 'unexpected')
       GROUP BY c.pillar
      HAVING SUM(b.limit_amount) > 0
    ) f;

  -- Each pillar floor spread over its groups by their share, the rest on the last.
  FOREACH v_pillar IN ARRAY ARRAY['needs', 'wants'] LOOP
    v_members := ARRAY(SELECT i FROM pg_catalog.generate_series(1, 3) i
                        WHERE v_pillars[i] = v_pillar ORDER BY i);
    v_floor := COALESCE((v_floors ->> v_pillar)::numeric, 0);
    v_member_total := 0;
    FOREACH v_k IN ARRAY v_members LOOP
      v_member_total := v_member_total + v_current[v_k];
    END LOOP;
    IF v_floor > 0 AND v_member_total > 0 THEN
      v_allocated := 0;
      FOR v_i IN 1..pg_catalog.cardinality(v_members) - 1 LOOP
        v_k := v_members[v_i];
        v_gfloor[v_k] := ROUND(v_floor * v_current[v_k] / v_member_total, 2);
        v_allocated := v_allocated + v_gfloor[v_k];
      END LOOP;
      v_k := v_members[pg_catalog.cardinality(v_members)];
      v_gfloor[v_k] := ROUND(v_floor - v_allocated, 2);
    END IF;
  END LOOP;

  -- ---- the cut ---------------------------------------------------------------
  v_cut := ROUND(v_current_total - v_target, 2);
  FOREACH v_pillar IN ARRAY ARRAY['wants', 'culture', 'unexpected', 'needs'] LOOP
    EXIT WHEN v_cut <= 0;
    v_members := ARRAY(SELECT i FROM pg_catalog.generate_series(1, 3) i
                        WHERE v_pillars[i] = v_pillar ORDER BY i);
    CONTINUE WHEN pg_catalog.cardinality(v_members) = 0;
    v_member_total := 0;
    v_reducible := 0;
    FOREACH v_k IN ARRAY v_members LOOP
      v_member_total := v_member_total + v_proposed[v_k];
      v_reducible := v_reducible + (v_proposed[v_k] - v_gfloor[v_k]);
    END LOOP;
    v_reducible := ROUND(v_reducible, 2);
    CONTINUE WHEN v_reducible <= 0;
    v_take := LEAST(v_cut, v_reducible);
    v_removed := 0;
    FOR v_i IN 1..pg_catalog.cardinality(v_members) LOOP
      v_k := v_members[v_i];
      IF v_i < pg_catalog.cardinality(v_members) THEN
        v_share := ROUND(v_take * v_proposed[v_k] / v_member_total, 2);
      ELSE
        v_share := ROUND(v_take - v_removed, 2);
      END IF;
      v_share := LEAST(v_share, ROUND(v_proposed[v_k] - v_gfloor[v_k], 2));
      v_proposed[v_k] := ROUND(v_proposed[v_k] - v_share, 2);
      v_removed := v_removed + v_share;
    END LOOP;
    v_cut := ROUND(v_cut - v_removed, 2);
  END LOOP;
  IF v_cut > 0 THEN
    RAISE EXCEPTION '%', c_refused_cut USING ERRCODE = c_err_conflict;
  END IF;

  -- A funded pillar is never zeroed nor left below its floor; a zeroed
  -- unfunded pillar is a warning, as in the engine.
  FOREACH v_pillar IN ARRAY ARRAY['wants', 'culture', 'unexpected', 'needs'] LOOP
    v_floor := COALESCE((v_floors ->> v_pillar)::numeric, 0);
    v_members := ARRAY(SELECT i FROM pg_catalog.generate_series(1, 3) i
                        WHERE v_pillars[i] = v_pillar ORDER BY i);
    v_member_total := 0;
    FOREACH v_k IN ARRAY v_members LOOP
      v_member_total := v_member_total + v_proposed[v_k];
    END LOOP;
    IF v_pillar <> 'needs' AND pg_catalog.cardinality(v_members) > 0
       AND v_member_total <= 0 THEN
      IF v_floor > 0 THEN
        RAISE EXCEPTION '%', c_refused_cut USING ERRCODE = c_err_conflict;
      END IF;
      v_warnings := v_warnings || pg_catalog.to_jsonb(
        v_pillar || ' đã bị cắt về 0 để hấp thụ khoản mua');
    END IF;
    IF v_floor > 0 AND v_member_total + 0.01 < v_floor THEN
      RAISE EXCEPTION '%', c_refused_cut USING ERRCODE = c_err_conflict;
    END IF;
  END LOOP;

  FOR v_i IN 1..3 LOOP
    v_daily_after := v_daily_after + v_proposed[v_i];
    v_allocations := v_allocations || pg_catalog.jsonb_build_array(pg_catalog.jsonb_build_object(
      'group_key', v_keys[v_i], 'pillar', v_pillars[v_i],
      'daily_amount', v_proposed[v_i]::text));
    v_before := v_before || pg_catalog.jsonb_build_object(v_keys[v_i], v_current[v_i]);
    v_after := v_after || pg_catalog.jsonb_build_object(v_keys[v_i], v_proposed[v_i]);
    v_pillar_before := v_pillar_before || pg_catalog.jsonb_build_object(
      v_pillars[v_i], COALESCE(v_pillar_before -> v_pillars[v_i], '{}'::jsonb)
        || pg_catalog.jsonb_build_object(v_keys[v_i], v_current[v_i]));
    v_pillar_after := v_pillar_after || pg_catalog.jsonb_build_object(
      v_pillars[v_i], COALESCE(v_pillar_after -> v_pillars[v_i], '{}'::jsonb)
        || pg_catalog.jsonb_build_object(v_keys[v_i], v_proposed[v_i]));
  END LOOP;
  v_daily_after := ROUND(v_daily_after, 2);
  v_unallocated := ROUND(v_available - v_daily_after * v_n, 2);

  -- ---- the option the user saw must be this cut ------------------------------
  -- Statements run in order, so a malformed option never reaches a cast.
  IF pg_catalog.jsonb_typeof(v_option -> 'allocations') IS DISTINCT FROM 'array'
     OR COALESCE(v_option ->> 'daily_allowance_after', '') !~ c_amount
     OR COALESCE(v_option ->> 'unallocated_amount', '') !~ c_amount THEN
    RAISE EXCEPTION 'Phương án đã thay đổi, hãy xem lại.' USING ERRCODE = c_err_conflict;
  END IF;
  IF pg_catalog.jsonb_array_length(v_option -> 'allocations') <> 3
     OR (v_option ->> 'daily_allowance_after')::numeric <> v_daily_after
     OR (v_option ->> 'unallocated_amount')::numeric <> v_unallocated
     OR EXISTS (
       SELECT 1 FROM pg_catalog.generate_series(1, 3) i
        WHERE NOT EXISTS (
          SELECT 1 FROM pg_catalog.jsonb_array_elements(v_option -> 'allocations') e
           WHERE e ->> 'group_key' = v_keys[i]
             AND e ->> 'pillar' = v_pillars[i]
             AND CASE WHEN e ->> 'daily_amount' ~ c_amount
                      THEN (e ->> 'daily_amount')::numeric = v_proposed[i]
                      ELSE false END)) THEN
    RAISE EXCEPTION 'Phương án đã thay đổi, hãy xem lại.' USING ERRCODE = c_err_conflict;
  END IF;

  -- ---- write -----------------------------------------------------------------
  -- Wallets are not tracked by the revision, so the wallet is checked here;
  -- the claim holds its row, so it cannot be archived before this commits.
  PERFORM 1 FROM public.accounts a
   WHERE a.id = v_proposal.account_id AND a.user_id = v_owner AND NOT a.is_archived;
  IF NOT FOUND THEN
    RAISE EXCEPTION 'Ví không khả dụng, hãy chọn ví khác.' USING ERRCODE = c_err_input;
  END IF;
  IF v_proposal.group_key IS NULL THEN
    RAISE EXCEPTION 'Đề xuất thiếu nhóm chi tiêu.' USING ERRCODE = c_err_input;
  END IF;

  INSERT INTO public.transactions (
    user_id, account_id, amount, transaction_type, transaction_date,
    raw_description, clean_description, category_id
  ) VALUES (
    v_owner, v_proposal.account_id, v_proposal.amount, 'expense', v_claim.checked_at,
    v_proposal.description, v_proposal.description, v_proposal.category_id
  ) RETURNING id INTO v_transaction_id;

  -- From the proposal's day on, never the database's CURRENT_DATE.
  FOR v_i IN 1..3 LOOP
    UPDATE public.daily_allocations a
       SET amount = v_proposed[v_i]
     WHERE a.plan_id = v_plan.id
       AND a.group_key = v_keys[v_i]
       AND a.alloc_date >= v_day;
  END LOOP;
  -- B4: the purchase's own group, from the proposal, on the row of the day
  -- the cut read, whatever its day_index says.
  UPDATE public.daily_allocations a
     SET actual_spent = a.actual_spent + v_proposal.amount
   WHERE a.plan_id = v_plan.id
     AND a.alloc_date = v_day
     AND a.group_key = v_proposal.group_key;

  UPDATE public.budget_plans
     SET plan_version = plan_version + 1,
         daily_allowance = v_daily_after,
         status = 'REBALANCED',
         updated_at = pg_catalog.now()
   WHERE id = v_plan.id;

  v_result := pg_catalog.jsonb_build_object(
    'plan_id', v_plan.id,
    'plan_version', v_plan.plan_version + 1,
    'proposal_id', v_proposal.id,
    'rebalanced', true,
    'before', v_before,
    'after', v_after,
    'pillar_before', v_pillar_before,
    'pillar_after', v_pillar_after,
    'daily_allowance_before', v_current_total,
    'daily_allowance_after', v_daily_after,
    'survival_floor', v_plan.survival_floor,
    'transaction_id', v_transaction_id,
    'warnings', v_warnings
  );
  -- Always PURCHASE_CONFIRMED: a proposal's amount is above zero.
  INSERT INTO public.budget_plan_events (
    plan_id, user_id, event_type, proposal, accepted,
    before_state, after_state, result, idempotency_key, request_fingerprint
  ) VALUES (
    v_plan.id, v_owner, 'PURCHASE_CONFIRMED', v_allocations, v_allocations,
    v_before, v_after, v_result, p_idempotency_key, v_fingerprint
  ) RETURNING id INTO v_event_id;

  UPDATE public.budget_plan_proposals
     SET status = 'APPLIED', applied_event_id = v_event_id
   WHERE id = v_proposal.id;
  RETURN v_result;
END;
$$;

REVOKE ALL ON FUNCTION public.confirm_budget_plan_proposal(uuid, text, bigint, uuid)
  FROM PUBLIC, anon;
GRANT EXECUTE ON FUNCTION public.confirm_budget_plan_proposal(uuid, text, bigint, uuid)
  TO authenticated, service_role;

COMMIT;
