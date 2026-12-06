-- ADR 0016: rebalance_plan is closed to every client.
--
-- It writes the cut, the price and the wallet its caller sends, so any
-- signed-in user could rewrite their plan with their own JWT through
-- /rest/v1/rpc/rebalance_plan, with no proposal and no tap behind it. A
-- purchase is applied only by confirm_budget_plan_proposal, which recomputes
-- the cut from a stored proposal the user tapped (ADR 0015) and does not call
-- rebalance_plan. The API route that called it is gone, so service_role loses
-- EXECUTE too: nothing calls the function any more.
--
-- The body is unchanged and the owner keeps EXECUTE. Safe to run again:
-- REVOKE only. Rollback is a new forward migration that grants EXECUTE back.
BEGIN;

REVOKE EXECUTE ON FUNCTION public.rebalance_plan(bigint, int, jsonb, jsonb, uuid)
  FROM PUBLIC, anon, authenticated, service_role;

COMMIT;
