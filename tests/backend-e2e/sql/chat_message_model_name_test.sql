-- ADR 0010: ai_chat_messages.model_name (202612090001) names the Gemini
-- model that answered an assistant message. It is diagnostic, not audit
-- evidence: like tool_name, tool_args and tool_result, the session owner can
-- write it through PostgREST, because the API writes with the owner's JWT.
-- This check pins that the column brings no grant and no policy of its own:
-- the owner reads it, another user and anon do not.
-- Runs as the migrating superuser in a transaction that is rolled back.
BEGIN;

CREATE FUNCTION pg_temp.new_user() RETURNS uuid LANGUAGE plpgsql AS $$
DECLARE
  v_user uuid := gen_random_uuid();
BEGIN
  INSERT INTO auth.users (id, email, aud, role)
  VALUES (v_user, v_user::text || '@example.com', 'authenticated', 'authenticated');
  RETURN v_user;
END;
$$;

CREATE FUNCTION pg_temp.as_role(p_user uuid, p_role text) RETURNS void LANGUAGE plpgsql AS $$
BEGIN
  PERFORM set_config('request.jwt.claims',
    json_build_object('sub', p_user, 'role', p_role)::text, true);
  EXECUTE format('SET LOCAL ROLE %I', p_role);
END;
$$;

-- The messages of one session that p_role sees for p_user; a role without
-- the privilege to read sees none.
CREATE FUNCTION pg_temp.visible(p_user uuid, p_role text, p_session bigint) RETURNS bigint
LANGUAGE plpgsql AS $$
DECLARE
  v_count bigint;
BEGIN
  PERFORM pg_temp.as_role(p_user, p_role);
  BEGIN
    SELECT count(*) INTO v_count FROM public.ai_chat_messages
     WHERE session_id = p_session AND model_name IS NOT NULL;
  EXCEPTION WHEN insufficient_privilege THEN
    v_count := 0;
  END;
  RESET ROLE;
  RETURN v_count;
END;
$$;

DO $$
DECLARE
  v_failures text[] := '{}';
  v_role text;
  v_privilege text;
  u1 uuid := pg_temp.new_user();
  u2 uuid := pg_temp.new_user();
  v_session bigint;
  v_seen text;
BEGIN
  -- The column: nullable text without a default.
  IF NOT EXISTS (
    SELECT 1 FROM information_schema.columns
     WHERE table_schema = 'public' AND table_name = 'ai_chat_messages'
       AND column_name = 'model_name' AND data_type = 'text'
       AND is_nullable = 'YES' AND column_default IS NULL
  ) THEN
    RAISE EXCEPTION 'ai_chat_messages.model_name is not a nullable text column';
  END IF;

  -- No grant of its own: the table's grants cover it, as they cover content.
  IF EXISTS (
    SELECT 1 FROM pg_attribute
     WHERE attrelid = 'public.ai_chat_messages'::regclass
       AND attname = 'model_name' AND attacl IS NOT NULL
  ) THEN
    v_failures := v_failures || 'model_name has a column-level grant'::text;
  END IF;
  FOREACH v_role IN ARRAY ARRAY['anon', 'authenticated', 'service_role'] LOOP
    FOREACH v_privilege IN ARRAY ARRAY['SELECT', 'INSERT', 'UPDATE', 'REFERENCES'] LOOP
      IF has_column_privilege(v_role, 'public.ai_chat_messages', 'model_name', v_privilege)
         IS DISTINCT FROM
         has_column_privilege(v_role, 'public.ai_chat_messages', 'content', v_privilege)
      THEN
        v_failures := v_failures
          || format('%s %s on model_name differs from content', v_role, v_privilege);
      END IF;
    END LOOP;
  END LOOP;

  -- No policy of its own: the owner-scoped policy is still the only one.
  IF (SELECT array_agg(policyname || ':' || cmd ORDER BY policyname)
        FROM pg_policies
       WHERE schemaname = 'public' AND tablename = 'ai_chat_messages')
     IS DISTINCT FROM ARRAY['chat_messages_all_own:ALL']
  THEN
    v_failures := v_failures || 'ai_chat_messages policies changed'::text;
  END IF;

  -- The owner stores and reads the model, as the API does with their JWT.
  INSERT INTO public.ai_chat_sessions (user_id) VALUES (u1) RETURNING id INTO v_session;
  PERFORM pg_temp.as_role(u1, 'authenticated');
  INSERT INTO public.ai_chat_messages (session_id, sender, content, model_name)
  VALUES (v_session, 'assistant', 'Chào bạn', 'gemini-3.6-flash');
  SELECT model_name INTO v_seen FROM public.ai_chat_messages WHERE session_id = v_session;
  RESET ROLE;
  IF v_seen IS DISTINCT FROM 'gemini-3.6-flash' THEN
    v_failures := v_failures || 'the owner does not read the model'::text;
  END IF;

  IF pg_temp.visible(u2, 'authenticated', v_session) <> 0 THEN
    v_failures := v_failures || 'another user reads the owner''s model'::text;
  END IF;
  IF pg_temp.visible(NULL, 'anon', v_session) <> 0 THEN
    v_failures := v_failures || 'anon reads the owner''s model'::text;
  END IF;

  IF cardinality(v_failures) > 0 THEN
    RAISE EXCEPTION 'chat message model checks failed:%',
      E'\n  - ' || array_to_string(v_failures, E'\n  - ');
  END IF;
  RAISE NOTICE 'ai_chat_messages.model_name is read only by the session owner';
END;
$$;

ROLLBACK;
