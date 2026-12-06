-- ADR 0017: the two writes a client still needs on budget_plans and
-- daily_allocations, as functions that check their caller.
--
-- create_budget_plan takes the setup answers, never the allocation: it
-- computes the plan and every daily row itself, with the rules of the Python
-- engine (compute_plan_totals), so a plan's allocation is always the
-- deterministic result of what its owner declared.
-- expire_overdue_budget_plans marks the caller's open plans past their last
-- Vietnam day as EXPIRED, on the database clock, as 202611280003 did once.
--
-- 202612060003 then takes INSERT, UPDATE and DELETE on both tables away from
-- clients. Safe to run again: CREATE OR REPLACE, REVOKE and GRANT only.
-- Rollback is a new forward migration that drops both functions.
BEGIN;

CREATE OR REPLACE FUNCTION public.create_budget_plan(
  p_title                   text,
  p_total_income            numeric,
  p_duration_days           int,
  p_savings_target          numeric,
  p_fixed_expenses          numeric,
  p_survival_floor_override numeric,
  p_food_ratio              int,
  p_transport_ratio         int,
  p_lifestyle_ratio         int,
  p_start_date              date,
  p_idempotency_key         uuid
) RETURNS public.budget_plans
LANGUAGE plpgsql SECURITY DEFINER SET search_path = '' AS $$
DECLARE
  c_err_unauthenticated constant text := '42501';
  c_err_input           constant text := '22023';
  -- NUMERIC(15, 2): the largest amount a money column holds, plus a cent.
  c_money_limit         constant numeric := 10000000000000;
  v_owner     uuid := auth.uid();
  v_plan      public.budget_plans%ROWTYPE;
  v_amount    numeric;
  v_spendable numeric;
  v_food      numeric;
  v_transport numeric;
BEGIN
  IF v_owner IS NULL THEN
    RAISE EXCEPTION 'Authentication required' USING ERRCODE = c_err_unauthenticated;
  END IF;

  -- The same bounds as BudgetPlanCreateInput: this function is reachable
  -- straight through PostgREST, without the API's validation.
  IF p_title IS NULL OR pg_catalog.char_length(p_title) NOT BETWEEN 1 AND 120 THEN
    RAISE EXCEPTION 'Tên kế hoạch không hợp lệ.' USING ERRCODE = c_err_input;
  END IF;
  IF p_duration_days IS NULL OR p_duration_days NOT BETWEEN 1 AND 365 THEN
    RAISE EXCEPTION 'Số ngày của kế hoạch không hợp lệ.' USING ERRCODE = c_err_input;
  END IF;
  -- Every day of the plan, and the day of margin the API reads on each side,
  -- must be a date the API can read (years 1 to 9999). No client can delete
  -- a plan, so one the API cannot read would stay broken.
  IF p_start_date IS NULL
     OR p_start_date NOT BETWEEN DATE '0001-01-02'
                             AND DATE '9999-12-29' - (p_duration_days - 1) THEN
    RAISE EXCEPTION 'Ngày bắt đầu không hợp lệ.' USING ERRCODE = c_err_input;
  END IF;
  FOREACH v_amount IN ARRAY ARRAY[
    p_total_income, p_savings_target, p_fixed_expenses,
    COALESCE(p_survival_floor_override, 0)
  ] LOOP
    IF v_amount IS NULL OR v_amount < 0 OR v_amount >= c_money_limit
       OR v_amount <> pg_catalog.round(v_amount, 2) THEN
      RAISE EXCEPTION 'Số tiền không hợp lệ.' USING ERRCODE = c_err_input;
    END IF;
  END LOOP;
  IF p_food_ratio IS NULL OR p_transport_ratio IS NULL OR p_lifestyle_ratio IS NULL
     OR p_food_ratio NOT BETWEEN 0 AND 100
     OR p_transport_ratio NOT BETWEEN 0 AND 100
     OR p_lifestyle_ratio NOT BETWEEN 0 AND 100
     OR p_food_ratio + p_transport_ratio + p_lifestyle_ratio <> 100 THEN
    RAISE EXCEPTION 'Group ratios must add up to 100' USING ERRCODE = c_err_input;
  END IF;

  -- A repeated key returns the plan already stored under it.
  IF p_idempotency_key IS NOT NULL THEN
    SELECT * INTO v_plan FROM public.budget_plans
     WHERE user_id = v_owner AND idempotency_key = p_idempotency_key;
    IF FOUND THEN
      RETURN v_plan;
    END IF;
  END IF;

  v_spendable := p_total_income - p_fixed_expenses - p_savings_target;
  IF v_spendable <= 0 THEN
    RAISE EXCEPTION 'Total income must exceed fixed expenses plus savings target'
      USING ERRCODE = c_err_input;
  END IF;
  -- Python rounds the exact quotient half away from zero; round() does too.
  -- Every division runs at scale 20: at its default scale a large quotient
  -- keeps only a digit or two past the cents, so it would round twice.
  v_food := pg_catalog.round(v_spendable::numeric(40, 20) * p_food_ratio / 100, 2);
  v_transport := pg_catalog.round(v_spendable::numeric(40, 20) * p_transport_ratio / 100, 2);

  INSERT INTO public.budget_plans (
    user_id, title, status, total_income, duration_days, savings_target,
    fixed_expenses, start_date, spendable_budget, daily_allowance,
    survival_floor, plan_version, config_version, idempotency_key
  ) VALUES (
    v_owner, p_title, 'ACTIVE', p_total_income, p_duration_days, p_savings_target,
    p_fixed_expenses, p_start_date, pg_catalog.round(v_spendable, 2),
    pg_catalog.round(v_spendable::numeric(40, 20) / p_duration_days, 2),
    pg_catalog.round(COALESCE(p_survival_floor_override,
      p_fixed_expenses::numeric(40, 20) / p_duration_days), 2),
    1, 'budget-engine-v1', p_idempotency_key
  )
  -- Two requests racing on one key: the second returns the first's plan.
  ON CONFLICT (user_id, idempotency_key) DO NOTHING
  RETURNING * INTO v_plan;
  IF NOT FOUND THEN
    SELECT * INTO v_plan FROM public.budget_plans
     WHERE user_id = v_owner AND idempotency_key = p_idempotency_key;
    RETURN v_plan;
  END IF;

  -- Each group total over every day: the rounded daily share, and the last
  -- day takes the remainder so the days sum back to the group total.
  INSERT INTO public.daily_allocations (
    plan_id, day_index, alloc_date, group_key, pillar, amount
  )
  SELECT v_plan.id, d.day, p_start_date + d.day - 1, g.group_key, g.pillar,
         CASE WHEN d.day < p_duration_days THEN g.daily
              ELSE g.total - g.daily * (p_duration_days - 1) END
    FROM (
      SELECT t.group_key, t.pillar, t.total,
             pg_catalog.round(t.total::numeric(40, 20) / p_duration_days, 2) AS daily
        FROM (VALUES
          ('food', 'needs', v_food),
          ('transport', 'needs', v_transport),
          -- The remainder lands on the last group so the split sums exactly.
          ('lifestyle', 'wants',
           pg_catalog.round(v_spendable - v_food - v_transport, 2))
        ) AS t(group_key, pillar, total)
    ) AS g
    CROSS JOIN pg_catalog.generate_series(1, p_duration_days) AS d(day);

  RETURN v_plan;
END;
$$;

REVOKE ALL ON FUNCTION public.create_budget_plan(
  text, numeric, int, numeric, numeric, numeric, int, int, int, date, uuid
) FROM PUBLIC, anon;
GRANT EXECUTE ON FUNCTION public.create_budget_plan(
  text, numeric, int, numeric, numeric, numeric, int, int, int, date, uuid
) TO authenticated, service_role;

CREATE OR REPLACE FUNCTION public.expire_overdue_budget_plans()
RETURNS int
LANGUAGE plpgsql SECURITY DEFINER SET search_path = '' AS $$
DECLARE
  v_owner uuid := auth.uid();
  v_count int;
BEGIN
  IF v_owner IS NULL THEN
    RAISE EXCEPTION 'Authentication required' USING ERRCODE = '42501';
  END IF;
  -- A plan runs through start_date + duration_days - 1 and expires at 00:00
  -- Asia/Ho_Chi_Minh the day after (ADR 0012). The day is the database's,
  -- never the caller's, so no one expires a plan early.
  UPDATE public.budget_plans
     SET status = 'EXPIRED'
   WHERE user_id = v_owner
     AND status IN ('ACTIVE', 'REBALANCED')
     AND start_date + duration_days - 1
         < (pg_catalog.now() AT TIME ZONE 'Asia/Ho_Chi_Minh')::date;
  GET DIAGNOSTICS v_count = ROW_COUNT;
  RETURN v_count;
END;
$$;

REVOKE ALL ON FUNCTION public.expire_overdue_budget_plans() FROM PUBLIC, anon;
GRANT EXECUTE ON FUNCTION public.expire_overdue_budget_plans()
  TO authenticated, service_role;

COMMIT;
