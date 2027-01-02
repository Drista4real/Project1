"""Apply the SQL migrations to a Supabase project over a direct connection.

The Supabase SQL editor works too, but this script applies a whole file and
reports what it found, so a migration cannot be half applied by accident.

Set DATABASE_URL temporarily in a dedicated shell. Existing entries in
backend/.env or the root .env take precedence over the shell variable.

    python -m scripts.apply_migrations --check
    python -m scripts.apply_migrations
    python -m scripts.apply_migrations --only 202611010002_chat_agent_slots.sql
"""

import argparse
import os
import sys
from pathlib import Path

if str(Path(__file__).resolve().parents[1]) not in sys.path:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

MIGRATIONS_DIR = Path(__file__).resolve().parents[1] / "supabase" / "migrations"


def _database_url(explicit: str | None) -> str:
    """Read the connection string from the argument, the environment or .env.

    The value is used to open a connection and is never printed.
    """
    if explicit:
        return explicit
    from dotenv import dotenv_values

    root = Path(__file__).resolve().parents[1]
    for path in (root / ".env", root.parent / ".env"):
        if path.is_file():
            value = dotenv_values(path, encoding="utf-8").get("DATABASE_URL")
            if value:
                return value
    return os.getenv("DATABASE_URL", "")


def _migration_files(only: str | None) -> list[Path]:
    """List the migration files in order, optionally filtered by name."""
    files = sorted(MIGRATIONS_DIR.glob("*.sql"))
    if not only:
        return files
    selected = [path for path in files if path.name == only]
    if not selected:
        raise SystemExit(f"No migration named {only} in {MIGRATIONS_DIR}")
    return selected


def _placeholder_password(url: str) -> bool:
    """Report whether the connection string still holds the template value."""
    return "[YOUR-PASSWORD]" in url or ":PASSWORD@" in url


# Public objects used by the API. Check the contract independently of the
# journal: recording a version does not guarantee its objects still exist.
REQUIRED_COLUMNS = {
    "ai_chat_sessions": (
        "id user_id title created_at updated_at budget_slots budget_slots_updated_at"
    ).split(),
    "ai_chat_messages": (
        "id session_id sender content context_snapshot created_at "
        "tool_name tool_args tool_result model_name"
    ).split(),
    "accounts": ["initial_income_request_id", "initial_income_payload"],
    "transactions": ["fixed_expense_plan_id", "external_ref", "counterpart_ref"],
    "linked_bank_accounts": (
        "id user_id account_id bank_code account_number account_name provider "
        "is_active created_at updated_at verification_code verified_at"
    ).split(),
    "budget_plans": (
        "id user_id title status total_income duration_days savings_target "
        "fixed_expenses start_date spendable_budget daily_allowance survival_floor "
        "plan_version config_version idempotency_key created_at updated_at goal_id"
    ).split(),
    "daily_allocations": (
        "id plan_id day_index alloc_date group_key pillar amount actual_spent"
    ).split(),
    "budget_plan_events": (
        "id plan_id user_id event_type proposal accepted before_state after_state "
        "result idempotency_key created_at request_fingerprint"
    ).split(),
    "finance_revisions": ["user_id", "revision"],
    "budget_plan_proposals": (
        "id user_id plan_id chat_session_id kind status plan_version source_revision "
        "local_date account_id category_id group_key amount description options "
        "digest algorithm_version floor_acknowledgement_required expires_at "
        "applied_event_id idempotency_key request_fingerprint created_at goal_id "
        "goal_is_new goal_name goal_target_amount goal_current_amount goal_target_date "
        "goal_sets_target_date goal_saved_amount"
    ).split(),
    "community_posts": (
        "id user_id plan_id author_name author_avatar_url title caption total_income "
        "fixed_expenses savings_target spendable_budget daily_allowance duration_days "
        "start_date groups_snapshot created_at updated_at"
    ).split(),
    "community_post_likes": ["post_id", "user_id", "created_at"],
    "community_post_comments": (
        "id post_id user_id author_name author_avatar_url content created_at"
    ).split(),
}

# An older overload of create_budget_plan_proposal cannot accept goal arguments.
REQUIRED_RPCS = (
    "record_wallet_initial_income(jsonb,text,bigint)",
    "validate_envelope_capacity(uuid,date)",
    "create_budget_plan(text,numeric,int,numeric,numeric,numeric,int,int,int,date,uuid)",
    "expire_overdue_budget_plans()",
    "create_budget_plan_proposal(text,bigint,int,bigint,date,numeric,jsonb,text,"
    "text,boolean,uuid,text,bigint,bigint,text,text,bigint,bigint,text,numeric,"
    "numeric,date,numeric)",
    "cancel_budget_plan_proposal(uuid)",
    "claim_budget_plan_proposal(uuid,text,uuid,text)",
    "confirm_budget_plan_proposal(uuid,text,bigint,uuid)",
    "confirm_goal_plan_proposal(uuid,text,bigint,uuid)",
    "current_budget_plan_id(uuid,date)",
    "goal_plan_allocation(date,date,date,numeric,numeric,numeric,numeric,numeric,"
    "numeric,numeric,numeric,numeric,numeric,numeric,numeric)",
    "merge_sepay_transfer(uuid,bigint,bigint,boolean)",
)


def _check(connection) -> bool:
    """Report both present and missing objects in the public schema."""
    tables = connection.execute(
        """SELECT table_name FROM information_schema.tables
           WHERE table_schema = 'public' AND table_type = 'BASE TABLE'"""
    ).fetchall()
    columns = connection.execute(
        """SELECT table_name, column_name FROM information_schema.columns
           WHERE table_schema = 'public'"""
    ).fetchall()
    functions = connection.execute(
        """SELECT wanted.signature FROM unnest(%s::text[]) AS wanted(signature)
           JOIN pg_catalog.pg_proc AS p
             ON p.oid = pg_catalog.to_regprocedure('public.' || wanted.signature)
           WHERE p.prokind = 'f'""",
        (list(REQUIRED_RPCS),),
    ).fetchall()
    present_tables = {name for (name,) in tables}
    present_columns = set(columns)
    present_functions = {name for (name,) in functions}
    checks = {}
    for table, names in REQUIRED_COLUMNS.items():
        checks[f"table {table}"] = table in present_tables
        for name in names:
            checks[f"column {table}.{name}"] = (table, name) in present_columns
    for signature in REQUIRED_RPCS:
        checks[f"rpc {signature}"] = signature in present_functions
    for label, exists in checks.items():
        print(f"[{'OK' if exists else 'MISSING'}] {label}")
    return all(checks.values())


def _check_history(connection, files: list[Path]) -> bool:
    """Supabase tracks versions. The local demo tracks full filenames."""
    if not files:
        print("[UNKNOWN] No local migration files found.")
        return False
    rows = connection.execute(
        """SELECT n.nspname || '.' || c.relname
           FROM pg_catalog.pg_class AS c
           JOIN pg_catalog.pg_namespace AS n ON n.oid = c.relnamespace
           WHERE (n.nspname, c.relname) IN (
             ('supabase_migrations', 'schema_migrations'),
             ('public', 'local_demo_migrations')
           ) AND c.relkind IN ('r', 'p')"""
    ).fetchall()
    journals = {name for (name,) in rows}
    if "supabase_migrations.schema_migrations" in journals:
        query = "SELECT version FROM supabase_migrations.schema_migrations"
        by_version = True
    elif "public.local_demo_migrations" in journals:
        query = "SELECT name FROM public.local_demo_migrations"
        by_version = False
    else:
        print("[UNKNOWN] No Supabase or local demo migration history found.")
        return False

    try:
        applied = {str(value) for (value,) in connection.execute(query).fetchall()}
    except Exception as error:  # noqa: BLE001 - avoid printing connection details
        print(f"[UNKNOWN] Cannot read migration history ({type(error).__name__}).")
        return False

    print("Migration history (Supabase)" if by_version else "Migration history (demo)")
    complete = True
    for path in files:
        key = path.name.partition("_")[0] if by_version else path.name
        recorded = key in applied
        print(f"[{'APPLIED' if recorded else 'PENDING'}] {path.name}")
        complete = complete and recorded
    return complete


def main() -> None:
    """Apply the migrations, or report the current state."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--database-url", help="PostgreSQL connection string")
    parser.add_argument("--only", help="Apply one migration file by name")
    parser.add_argument(
        "--check",
        action="store_true",
        help="Check schema and recorded migrations without applying changes",
    )
    args = parser.parse_args()

    url = _database_url(args.database_url)
    if not url:
        raise SystemExit(
            "No DATABASE_URL found. Set it for this migration session only. "
            "See backend/README.md for connection and target checks."
        )
    if _placeholder_password(url):
        raise SystemExit(
            "DATABASE_URL still holds the template password.\n"
            "Check the target and credentials before running migrations. "
            "See backend/README.md."
        )

    try:
        import psycopg
    except ImportError as error:
        raise SystemExit(
            'psycopg is not installed. Run: pip install "psycopg[binary]"'
        ) from error

    files = _migration_files(args.only)
    # The migration files carry their own BEGIN/COMMIT, so the connection
    # runs in autocommit mode. A failure inside a file rolls that file back
    # on its own; the script then stops instead of applying the next one.
    try:
        connection = psycopg.connect(url, autocommit=True, connect_timeout=15)
    except Exception as error:  # noqa: BLE001 - reported to the operator
        raise SystemExit(f"Could not connect to the database: {error}") from error

    with connection:
        if args.check:
            schema_ok = _check(connection)
            history_ok = _check_history(connection, files)
            if not schema_ok or not history_ok:
                raise SystemExit(1)
            return
        for path in files:
            sql = path.read_text(encoding="utf-8")
            try:
                connection.execute(sql)
            except Exception as error:  # noqa: BLE001 - reported to the operator
                raise SystemExit(
                    f"{path.name} failed and was rolled back: {error}"
                ) from error
            print(f"applied {path.name}")
        _check(connection)


if __name__ == "__main__":
    main()
