-- Run after all migrations on the isolated PostgreSQL 17 test database.
-- Effective privilege checks include grants inherited through PUBLIC.
BEGIN;
DO $$
DECLARE
  client text;
  tbl regclass;
  wallet_rpc regprocedure := 'public.record_wallet_initial_income(jsonb,text,bigint)'::regprocedure;
  note_ids regclass := pg_get_serial_sequence('public.notes', 'id')::regclass;
BEGIN
  IF NOT (SELECT relrowsecurity FROM pg_class WHERE oid = 'public.notes'::regclass)
     OR EXISTS (SELECT FROM pg_policy WHERE polrelid = 'public.notes'::regclass) THEN
    RAISE EXCEPTION 'The connection-test table must have RLS and no client policy';
  END IF;
  FOREACH client IN ARRAY ARRAY['anon','authenticated'] LOOP
    IF has_table_privilege(client, 'public.notes', 'SELECT, INSERT, UPDATE, DELETE')
       OR has_any_column_privilege(client, 'public.notes', 'SELECT, INSERT, UPDATE, REFERENCES')
       OR has_sequence_privilege(client, note_ids, 'SELECT, UPDATE, USAGE') THEN
      RAISE EXCEPTION '% can access the connection-test table or its identity', client;
    END IF;
    FOR tbl IN SELECT oid FROM pg_class
        WHERE relnamespace = 'public'::regnamespace AND relkind IN ('r','p')
    LOOP
      IF has_table_privilege(client, tbl, 'TRIGGER, TRUNCATE, REFERENCES, MAINTAIN')
         OR has_any_column_privilege(client, tbl, 'REFERENCES') THEN
        RAISE EXCEPTION '% has administrative privileges on %', client, tbl;
      END IF;
      IF client = 'anon' AND (
          has_table_privilege(client, tbl, 'INSERT, UPDATE, DELETE')
          OR has_any_column_privilege(client, tbl, 'INSERT, UPDATE')
          OR (tbl <> 'public.categories'::regclass AND has_any_column_privilege(client, tbl, 'SELECT'))
      ) THEN
        RAISE EXCEPTION 'Unexpected signed-out access to %', tbl;
      END IF;
    END LOOP;
  END LOOP;
  IF has_function_privilege('anon', wallet_rpc, 'EXECUTE')
     OR has_function_privilege('anon', 'public.handle_updated_at()', 'EXECUTE')
     OR NOT has_function_privilege('authenticated', wallet_rpc, 'EXECUTE')
     OR NOT has_function_privilege('service_role', wallet_rpc, 'EXECUTE')
     OR NOT has_table_privilege('service_role', 'public.notes', 'SELECT') THEN
    RAISE EXCEPTION 'Unexpected RPC or server access';
  END IF;
END;
$$;

-- Supabase guests have a UID and an authenticated JWT. Two new guests
-- must still receive separate wallets and be able to update their own.
DO $$
DECLARE
  guest uuid := gen_random_uuid();
  other_guest uuid := gen_random_uuid();
  affected integer;
BEGIN
  INSERT INTO auth.users (id, aud, role, is_anonymous) VALUES
    (guest, 'authenticated', 'authenticated', true),
    (other_guest, 'authenticated', 'authenticated', true);
  PERFORM set_config('request.jwt.claims', json_build_object(
    'sub', guest, 'role', 'authenticated', 'is_anonymous', true)::text, true);
  SET LOCAL ROLE authenticated;
  UPDATE public.accounts SET name = 'Guest wallet' WHERE user_id IN (guest, other_guest);
  GET DIAGNOSTICS affected = ROW_COUNT;
  IF affected <> 1 OR NOT EXISTS (
      SELECT FROM public.accounts WHERE user_id = guest AND name = 'Guest wallet'
    ) OR EXISTS (SELECT FROM public.accounts WHERE user_id = other_guest) THEN
    RAISE EXCEPTION 'Guest wallet ownership check failed';
  END IF;
  RESET ROLE;
END;
$$;
ROLLBACK;
