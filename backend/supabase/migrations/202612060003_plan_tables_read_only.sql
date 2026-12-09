-- ADR 0017: budget_plans, daily_allocations and budget_plan_events are
-- read-only to clients.
--
-- 202611010001 gave every client role ALL on the two plan tables and a FOR
-- ALL policy for the owner, so a user's own JWT could set any allocation,
-- status or version straight through /rest/v1, with no proposal and no tap
-- behind it (ADR 0013, 0015). Plans are now written only by the SECURITY
-- DEFINER functions that check their caller: create_budget_plan and
-- expire_overdue_budget_plans (202612060002) and confirm_budget_plan_proposal
-- (202611300002). Those run as their owner, so neither the grants nor the
-- policies below stop them. budget_plan_events lost its client writes in
-- 202611290001; only its policy is narrowed here.
--
-- service_role keeps its grants: it is a server-only key the API does not
-- use. Apply after 202612060002 and after deploying the API that calls it,
-- or plan creation and expiry fail. Safe to run again: REVOKE, GRANT and
-- DROP/CREATE POLICY only. Rollback is a new forward migration.
BEGIN;

REVOKE ALL ON TABLE public.budget_plans, public.daily_allocations
  FROM PUBLIC, anon, authenticated;
GRANT SELECT ON TABLE public.budget_plans, public.daily_allocations TO authenticated;

DROP POLICY IF EXISTS "budget_plans_all_own" ON public.budget_plans;
DROP POLICY IF EXISTS "budget_plans_select_own" ON public.budget_plans;
CREATE POLICY "budget_plans_select_own" ON public.budget_plans
  FOR SELECT TO authenticated
  USING ((SELECT auth.uid()) = user_id);

DROP POLICY IF EXISTS "daily_allocations_own" ON public.daily_allocations;
DROP POLICY IF EXISTS "daily_allocations_select_own" ON public.daily_allocations;
CREATE POLICY "daily_allocations_select_own" ON public.daily_allocations
  FOR SELECT TO authenticated
  USING (EXISTS (
    SELECT 1 FROM public.budget_plans p
     WHERE p.id = plan_id AND p.user_id = (SELECT auth.uid())
  ));

DROP POLICY IF EXISTS "budget_plan_events_own" ON public.budget_plan_events;
DROP POLICY IF EXISTS "budget_plan_events_select_own" ON public.budget_plan_events;
CREATE POLICY "budget_plan_events_select_own" ON public.budget_plan_events
  FOR SELECT TO authenticated
  USING ((SELECT auth.uid()) = user_id);

COMMIT;
