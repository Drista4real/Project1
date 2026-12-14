#!/bin/sh
set -eu
# Compose may restart this one-shot service when adding postman-gateway.
# Only reuse a completed bootstrap on the same disposable database and inputs.
manifest=$(sha256sum /migrate.sh /schema.sql /migrations/*.sql /sql-tests/*.sql /fixtures/*.json)
digest=$(printf '%s\n' "$manifest" | sha256sum)
digest=${digest%% *}
state=$(psql -XqAt -v ON_ERROR_STOP=1 -c "
  SELECT CASE
    WHEN to_regclass('e2e_bootstrap.completed') IS NOT NULL THEN 'marked'
    WHEN to_regclass('public.profiles') IS NOT NULL THEN 'unmarked'
    ELSE 'empty'
  END")
if [ "$state" = marked ]; then
  previous=$(psql -XqAt -v ON_ERROR_STOP=1 -c "
    SELECT digest FROM e2e_bootstrap.completed WHERE EXISTS (
      SELECT FROM pg_policies WHERE schemaname='public'
      AND tablename='profiles' AND policyname='profiles_select_own'
    )")
  if [ "$previous" = "$digest" ]; then
    echo "E2E bootstrap already complete; inputs match. Reusing database."
    exit 0
  fi
fi
if [ "$state" != empty ]; then
  echo "E2E bootstrap incomplete or changed. Use a fresh disposable project." >&2
  exit 1
fi

psql -v ON_ERROR_STOP=1 -f /schema.sql
for migration in /migrations/*.sql; do
  echo "Applying $migration"
  psql -v ON_ERROR_STOP=1 -f "$migration"
done
# Catalog checks (grants, default ACLs, view options) that HTTP tests cannot see.
for check in /sql-tests/*.sql; do
  echo "Checking $check"
  psql -v ON_ERROR_STOP=1 -f "$check"
done

# Only mark success after schema, migrations and all SQL tests succeeded.
psql -X -1 -v ON_ERROR_STOP=1 -v digest="$digest" <<'SQL'
CREATE SCHEMA e2e_bootstrap;
REVOKE ALL ON SCHEMA e2e_bootstrap FROM PUBLIC, anon, authenticated;
CREATE TABLE e2e_bootstrap.completed (digest text PRIMARY KEY);
REVOKE ALL ON e2e_bootstrap.completed FROM PUBLIC, anon, authenticated;
INSERT INTO e2e_bootstrap.completed VALUES (:'digest');
SQL
echo "E2E bootstrap completed."
