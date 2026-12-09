-- ADR 0010: name the Gemini model that answered an assistant message, so a
-- turn that ran on the fallback model can be told apart from one that ran
-- on the primary.
--
-- Diagnostic only, not audit evidence: like tool_name, tool_args and
-- tool_result, the session owner can write it through PostgREST, because
-- the API writes with the owner's JWT. The server log is the record to
-- trust. The table's grants and its chat_messages_all_own policy already
-- cover a new column; nothing is granted or changed here.
--
-- The API stores the message without the model until this is applied, so
-- the API may be deployed first. Safe to run again. Rollback is a new
-- forward migration.
BEGIN;

ALTER TABLE public.ai_chat_messages
    ADD COLUMN IF NOT EXISTS model_name TEXT;

COMMIT;
