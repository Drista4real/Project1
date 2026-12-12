"""Check migration readiness against controlled PostgreSQL catalog results."""

import sys
from types import SimpleNamespace

import pytest

from scripts import apply_migrations

EARLY = "202611010002_chat_agent_slots.sql"
LATE = "202612110002_confirm_goal_plan_proposal.sql"


class Catalog:
    """A read-only catalog with no chat tables, RPCs or tracking by default."""

    tables = {"budget_plans", "daily_allocations", "budget_plan_events"}
    columns = set()
    functions = set()
    journals = {}

    def __enter__(self):
        return self

    def __exit__(self, *args):
        pass

    def execute(self, sql, params=None):
        query = " ".join(sql.lower().split())
        assert query.startswith("select ")
        if "information_schema.tables" in query:
            rows = [(name,) for name in self.tables]
        elif "information_schema.columns" in query:
            rows = list(self.columns)
        elif "to_regprocedure" in query:
            rows = [(name,) for name in self.functions]
        elif "pg_class" in query:
            rows = [(journal,) for journal in self.journals]
        else:
            for journal, entries in self.journals.items():
                if f"from {journal}" in query:
                    if entries is None:
                        raise PermissionError("private driver details")
                    rows = [(name,) for name in entries]
                    break
            else:
                raise AssertionError(query)
        return SimpleNamespace(fetchall=lambda: rows)


@pytest.fixture
def check(monkeypatch, tmp_path, capsys):
    for name in [EARLY, LATE]:
        (tmp_path / name).write_text("SELECT 1;", encoding="utf-8")
    monkeypatch.setattr(apply_migrations, "MIGRATIONS_DIR", tmp_path)
    monkeypatch.setattr(
        sys, "argv", ["apply_migrations", "--database-url", "test", "--check"]
    )

    def run(catalog):
        driver = SimpleNamespace(connect=lambda *a, **kw: catalog)
        monkeypatch.setitem(sys.modules, "psycopg", driver)
        try:
            apply_migrations.main()
        except SystemExit as error:
            status = error.code
        else:
            status = 0
        return status, capsys.readouterr().out

    return run


def test_missing_chat_tables_and_columns_are_not_silently_skipped(check):
    status, output = check(Catalog())
    assert "[MISSING] table ai_chat_sessions" in output
    assert "[MISSING] table ai_chat_messages" in output
    assert "[MISSING] column ai_chat_sessions.budget_slots" in output
    for name in ["tool_name", "tool_args", "tool_result", "model_name"]:
        assert f"[MISSING] column ai_chat_messages.{name}" in output
    assert "[MISSING] rpc confirm_goal_plan_proposal(" in output
    assert status == 1


def test_partial_schema_reports_the_missing_column_even_with_complete_history(check):
    db = Catalog()
    db.tables = db.tables | {"ai_chat_sessions", "ai_chat_messages"}
    db.columns = {("ai_chat_messages", "tool_name"), ("other", "tool_args")}
    db.journals = {
        "supabase_migrations.schema_migrations": ["202611010002", "202612110002"]
    }
    status, output = check(db)
    assert "[OK] column ai_chat_messages.tool_name" in output
    assert "[MISSING] column ai_chat_messages.tool_args" in output
    assert "[MISSING] column budget_plans.goal_id" in output
    assert status == 1


def test_missing_older_version_is_pending_even_with_newer_entry(check):
    db = Catalog()
    db.journals = {"supabase_migrations.schema_migrations": ["202612110002"]}
    status, output = check(db)
    assert f"[PENDING] {EARLY}" in output
    assert f"[APPLIED] {LATE}" in output
    assert status == 1


@pytest.mark.parametrize(
    "journals", [{}, {"supabase_migrations.schema_migrations": None}]
)
def test_absent_or_unreadable_history_is_unknown_not_pending(check, journals):
    db = Catalog()
    db.journals = journals
    status, output = check(db)
    assert "[UNKNOWN]" in output
    assert "[PENDING]" not in output
    assert "private driver details" not in output
    assert status == 1


def test_local_demo_records_filenames_not_just_versions(check):
    db = Catalog()
    db.journals = {"public.local_demo_migrations": [EARLY]}
    _, output = check(db)
    assert f"[APPLIED] {EARLY}" in output
    assert f"[PENDING] {LATE}" in output


def test_a_complete_catalog_still_requires_a_record_for_each_file(check):
    db = Catalog()
    db.journals = {"supabase_migrations.schema_migrations": []}
    _, output = check(db)
    assert output.count("[PENDING]") == 2
    db.tables = set(apply_migrations.REQUIRED_COLUMNS)
    db.columns = {
        (table, column)
        for table, columns in apply_migrations.REQUIRED_COLUMNS.items()
        for column in columns
    }
    db.functions = set(apply_migrations.REQUIRED_RPCS)
    status, output = check(db)
    assert status == 1
    assert output.count("[PENDING]") == 2
    db.journals = {
        "supabase_migrations.schema_migrations": ["202611010002", "202612110002"]
    }
    status, output = check(db)
    assert status == 0
    assert "[MISSING]" not in output
    assert output.count("[APPLIED]") == 2
