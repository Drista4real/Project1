-- Expire open budget plans past their last day.
--
-- A plan is valid through start_date + duration_days - 1 and expires at
-- 00:00 Asia/Ho_Chi_Minh the day after (ADR 0012). Plans that ended before
-- the API started expiring them are still ACTIVE or REBALANCED, so their
-- spending is still read as if they were running. This update brings them
-- in line; from now on the API expires a plan whenever it lists open plans.
--
-- Data only: no function, grant or constraint. Overlapping plans are left as
-- they are; the API chooses the one current plan (ADR 0012).
--
-- Safe to run again: the WHERE clause only matches open overdue plans.
-- Rollback is a new forward migration.
BEGIN;

UPDATE public.budget_plans
   SET status = 'EXPIRED'
 WHERE status IN ('ACTIVE', 'REBALANCED')
   AND start_date + duration_days - 1
       < (pg_catalog.now() AT TIME ZONE 'Asia/Ho_Chi_Minh')::date;

COMMIT;
