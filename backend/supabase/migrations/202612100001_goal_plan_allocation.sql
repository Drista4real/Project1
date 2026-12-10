-- Goal plan allocation (ADR 0018): the engine of backend/app/domain/goal_plan.py
-- (review_goal_plan) computed again in the database, so the confirming RPC can
-- recompute the plan the user tapped instead of trusting a stored one.
--
-- It is pure: it reads no table and writes nothing; the caller reads R, today's
-- allocation, today's spending, the marked fixed expenses and the category
-- limits. It returns the engine's result as jsonb with the same keys and the
-- same text for every amount, so the two compare equal or not at all.
-- tests/backend-e2e/sql/goal_plan_allocation_test.sql and
-- backend/tests/unit/test_goal_plan.py check both against the independently
-- computed cases of backend/tests/fixtures/goal_plan_cases.json; a change here
-- must be made in the engine and in those cases too.
--
-- Rounding is create_budget_plan's: half away from zero to the cent. Every
-- division runs at scale 20, as there, but on numeric(60, 20): a product of two
-- 13-digit amounts does not fit numeric(40, 20). Only the pillars needs and
-- wants hold a plan group, so culture and unexpected limits never constrain.

CREATE OR REPLACE FUNCTION public.goal_plan_allocation(
  p_today                 date,
  p_current_plan_last_day date,
  p_target_date           date,
  p_remaining_balance     numeric,
  p_today_food            numeric,
  p_today_transport       numeric,
  p_today_lifestyle       numeric,
  p_today_spent           numeric,
  p_fixed_expenses        numeric,
  p_marked_fixed          numeric,
  p_target_amount         numeric,
  p_current_amount        numeric,
  p_saved_amount          numeric,
  p_needs_limit           numeric,
  p_wants_limit           numeric
) RETURNS jsonb
LANGUAGE plpgsql IMMUTABLE STRICT SET search_path = '' AS $$
DECLARE
  c_keys    constant text[] := ARRAY['food', 'transport', 'lifestyle'];
  c_pillars constant text[] := ARRAY['needs', 'needs', 'wants'];
  v_start     date := p_today + 1;
  v_n         int := p_current_plan_last_day - (p_today + 1) + 1;
  v_d         int := p_target_date - (p_today + 1) + 1;
  v_g         numeric := p_target_amount - p_current_amount - p_saved_amount;
  v_today     numeric[] := ARRAY[p_today_food, p_today_transport, p_today_lifestyle];
  v_result    jsonb;
  v_savings   numeric;
  v_cents     numeric;
  v_carry     numeric;
  v_fixed_new numeric;
  v_spendable numeric;
  v_survival  numeric;
  v_needs_f   numeric;
  v_wants_f   numeric;
  v_members   numeric;
  v_floor     numeric[] := ARRAY[0, 0, 0]::numeric[];
  v_raised    numeric[] := ARRAY[0, 0, 0]::numeric[];
  v_total     numeric[];
  v_shortfall numeric;
  v_needs     numeric;
  v_food      numeric;
  v_cut       text;
  v_below     boolean;
  v_daily     numeric;
  v_last      numeric[] := ARRAY[0, 0, 0]::numeric[];
  v_groups    jsonb := '[]'::jsonb;
BEGIN
  v_result := pg_catalog.jsonb_build_object(
    'algorithm_version', 'goal-plan-v1',
    'start_date', pg_catalog.to_char(v_start, 'YYYY-MM-DD'),
    'duration_days', v_n,
    'days_to_target', v_d,
    'goal_remaining', pg_catalog.round(v_g, 2)::text,
    'not_applicable_reason', NULL, 'savings_target', NULL, 'carry', NULL,
    'fixed_new', NULL, 'total_income', NULL, 'spendable_budget', NULL,
    'survival_floor', NULL, 'infeasible_reason', NULL, 'cut_level', NULL,
    'below_floor', NULL, 'daily_allowance', NULL, 'groups', '[]'::jsonb,
    'level', NULL);
  IF v_n <= 0 THEN
    RETURN v_result || '{"not_applicable_reason": "NO_DAYS_LEFT"}';
  END IF;
  IF v_d < 1 THEN
    RETURN v_result || '{"not_applicable_reason": "DEADLINE_NOT_AFTER_TODAY"}';
  END IF;
  IF v_g <= 0 THEN
    RETURN v_result || '{"not_applicable_reason": "GOAL_REACHED"}';
  END IF;

  -- The deadline inside the plan sets the whole remainder aside; otherwise the
  -- goal's even pace, rounded up to the cent in integers.
  IF v_d <= v_n THEN
    v_savings := v_g;
  ELSE
    v_cents := v_g * 100 * v_n;
    v_savings := (pg_catalog.div(v_cents, v_d)
                  + CASE WHEN pg_catalog.mod(v_cents, v_d) > 0 THEN 1 ELSE 0 END) / 100;
  END IF;
  v_carry := p_remaining_balance
             - GREATEST(0, p_today_food + p_today_transport + p_today_lifestyle - p_today_spent);
  v_fixed_new := GREATEST(0, p_fixed_expenses - p_marked_fixed);
  v_spendable := v_carry - v_savings;
  -- The floor create_budget_plan stores (202612060002_budget_plan_write_rpcs.sql).
  v_survival := pg_catalog.round(v_fixed_new::numeric(40, 20) / v_n, 2);
  v_result := v_result || pg_catalog.jsonb_build_object(
    'savings_target', pg_catalog.round(v_savings, 2)::text,
    'carry', pg_catalog.round(v_carry, 2)::text,
    'fixed_new', pg_catalog.round(v_fixed_new, 2)::text,
    'total_income', pg_catalog.round(v_carry + v_fixed_new, 2)::text,
    'spendable_budget', pg_catalog.round(v_spendable, 2)::text,
    'survival_floor', v_survival::text);
  IF v_spendable <= 0 THEN
    RETURN v_result || '{"infeasible_reason": "NO_SPENDABLE_MONEY", "level": "INFEASIBLE"}';
  END IF;

  -- Envelope floors as _pillar_floors(capacity, n) and _group_floors: the daily
  -- pillar floor, spread over its groups by today's share, the rest on the last.
  -- A funded pillar with no allocation today puts it all on its first group.
  v_needs_f := CASE WHEN p_needs_limit > 0
                    THEN pg_catalog.round(p_needs_limit::numeric(60, 20) / v_n, 2) ELSE 0 END;
  v_wants_f := CASE WHEN p_wants_limit > 0
                    THEN pg_catalog.round(p_wants_limit::numeric(60, 20) / v_n, 2) ELSE 0 END;
  v_members := p_today_food + p_today_transport;
  IF v_needs_f > 0 AND v_members > 0 THEN
    v_floor[1] := pg_catalog.round((v_needs_f * p_today_food)::numeric(60, 20) / v_members, 2);
    v_floor[2] := pg_catalog.round(v_needs_f - v_floor[1], 2);
  ELSIF v_needs_f > 0 THEN
    v_floor[1] := v_needs_f;
  END IF;
  v_floor[3] := v_wants_f;
  FOR v_k IN 1..3 LOOP
    v_floor[v_k] := v_floor[v_k] * v_n;
  END LOOP;
  IF v_floor[1] + v_floor[2] + v_floor[3] > v_spendable THEN
    RETURN v_result || '{"infeasible_reason": "BELOW_CATEGORY_LIMITS", "level": "INFEASIBLE"}';
  END IF;

  -- A group under its floor is first raised to it. Lifestyle (wants) is cut
  -- first, then food and transport (needs) in their baseline ratio.
  FOR v_k IN 1..3 LOOP
    v_raised[v_k] := GREATEST(v_today[v_k] * v_n, v_floor[v_k]);
  END LOOP;
  v_shortfall := v_raised[1] + v_raised[2] + v_raised[3] - v_spendable;
  IF v_shortfall <= 0 THEN
    v_cut := 'FITS';
    v_total := ARRAY[v_raised[1], v_raised[2], v_raised[3] - v_shortfall];
  ELSIF v_raised[3] - v_shortfall >= v_floor[3] THEN
    v_cut := 'CUT_WANTS';
    v_total := ARRAY[v_raised[1], v_raised[2], v_raised[3] - v_shortfall];
  ELSE
    v_cut := 'CUT_NEEDS';
    v_needs := v_spendable - v_floor[3];
    IF v_members = 0 THEN
      v_food := v_floor[1];
    ELSE
      v_food := pg_catalog.round((v_needs * p_today_food)::numeric(60, 20) / v_members, 2);
    END IF;
    v_food := LEAST(GREATEST(v_food, v_floor[1]), v_needs - v_floor[2]);
    v_total := ARRAY[v_food, v_needs - v_food, v_floor[3]];
  END IF;

  -- create_budget_plan's rows: the rounded daily share, the last day the rest.
  FOR v_k IN 1..3 LOOP
    v_daily := pg_catalog.round(v_total[v_k]::numeric(60, 20) / v_n, 2);
    v_last[v_k] := v_total[v_k] - v_daily * (v_n - 1);
    IF v_last[v_k] < 0 THEN
      RETURN v_result || '{"infeasible_reason": "TOO_SMALL_TO_SPLIT", "level": "INFEASIBLE"}';
    END IF;
    v_groups := v_groups || pg_catalog.jsonb_build_array(pg_catalog.jsonb_build_object(
      'group_key', c_keys[v_k],
      'pillar', c_pillars[v_k],
      'daily_before', pg_catalog.round(v_today[v_k], 2)::text,
      'total_amount', pg_catalog.round(v_total[v_k], 2)::text,
      'daily_amount', v_daily::text,
      'last_day_amount', pg_catalog.round(v_last[v_k], 2)::text));
  END LOOP;
  -- The last day takes the remainder, so it can fall under the daily floor.
  IF v_last[1] + v_last[2] < v_needs_f OR v_last[3] < v_wants_f THEN
    RETURN v_result || '{"infeasible_reason": "BELOW_CATEGORY_LIMITS", "level": "INFEASIBLE"}';
  END IF;

  -- As the purchase verdict compares A on the first day
  -- (202611300002_confirm_budget_plan_proposal.sql): against the stored daily
  -- floor times n. Equal is not below.
  v_below := v_spendable < v_survival * v_n;
  RETURN v_result || pg_catalog.jsonb_build_object(
    'cut_level', v_cut,
    'below_floor', v_below,
    'daily_allowance', pg_catalog.round(v_spendable::numeric(60, 20) / v_n, 2)::text,
    'groups', v_groups,
    'level', CASE WHEN v_below THEN 'BELOW_FLOOR' ELSE v_cut END);
END;
$$;

-- Only the confirming RPC needs it, and it runs as the owner.
REVOKE ALL ON FUNCTION public.goal_plan_allocation(
  date, date, date, numeric, numeric, numeric, numeric, numeric, numeric,
  numeric, numeric, numeric, numeric, numeric, numeric
) FROM PUBLIC, anon, authenticated;
