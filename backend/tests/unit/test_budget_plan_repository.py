"""Tests for the budget plan persistence port.

Two behaviours of the budget engine can only be proven at the database
boundary, so they are pinned here as well as in the end-to-end suite:

* a stale ``plan_version`` is refused with HTTP 409, and
* a repeated ``idempotency_key`` returns the stored plan instead of writing
  a second one.

The doubles below speak the same chainable PostgREST dialect the real
client uses, so the assertions describe the queries the repository really
issues.
"""

import re
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from unittest.mock import Mock
from uuid import uuid4

import pytest
from postgrest.exceptions import APIError

from app.domain.budget_plan import (
    LOCAL_TIMEZONE,
    BudgetPlan,
    BudgetPlanCreateInput,
)
from app.domain.transactions import TransactionError
from app.infrastructure.repositories.budget_plans import (
    SupabaseBudgetPlanRepository,
    _rpc_error,
    _to_plan,
)

USER = "11111111-1111-4111-8111-111111111111"


class _Query:
    """A chainable PostgREST query double."""

    def __init__(self, result=None, error=None):
        self.result = result
        self.error = error
        self.filters: list[tuple] = []

    def select(self, columns="*", **kwargs):
        return self

    def eq(self, column, value):
        self.filters.append((column, value))
        return self

    def order(self, *args, **kwargs):
        return self

    def range(self, *args, **kwargs):
        return self

    def in_(self, column, values):
        self.filters.append((column, tuple(values)))
        return self

    def lte(self, column, value):
        self.filters.append((column, "lte", value))
        return self

    def limit(self, count):
        return self

    def execute(self):
        if self.error is not None:
            error = self.error
            self.error = None
            raise error
        return self.result


class _RpcQuery:
    """A query double for the rebalance RPC."""

    def __init__(self, result=None, error=None):
        self.result = result
        self.error = error
        self.payload: dict | None = None

    def execute(self):
        if self.error is not None:
            error = self.error
            self.error = None
            raise error
        return self.result


class _Client:
    """A Supabase client double that hands out prepared queries."""

    def __init__(self, queries=(), rpc=None):
        self.queries = list(queries)
        self.rpc_query = rpc
        self.requested: list[str] = []
        self.rpc_payloads: list[dict] = []

    def table(self, name):
        self.requested.append(name)
        return self.queries.pop(0)

    def rpc(self, name, payload):
        self.rpc_payloads.append({"name": name, "payload": payload})
        return self.rpc_query


def _result(data):
    result = Mock()
    result.data = data
    result.count = len(data) if isinstance(data, list) else 0
    return result


def _stored_plan(**overrides) -> dict:
    """The row shape the database returns for a stored plan."""
    payload = {
        "id": 42,
        "title": "Kế hoạch chi tiêu",
        "status": "ACTIVE",
        "total_income": "8000000.00",
        "duration_days": 7,
        "savings_target": "1000000.00",
        "fixed_expenses": "1400000.00",
        "start_date": "2026-11-01",
        "spendable_budget": "5600000.00",
        "daily_allowance": "800000.00",
        "survival_floor": "200000.00",
        "plan_version": 1,
        "config_version": "budget-engine-v1",
        "idempotency_key": None,
        "created_at": "2026-11-01T00:00:00+00:00",
        "updated_at": "2026-11-01T00:00:00+00:00",
    }
    payload.update(overrides)
    return payload


def _input(**overrides) -> BudgetPlanCreateInput:
    """The setup answers of ``_stored_plan()``."""
    payload = {
        "total_income": Decimal("8000000"),
        "duration_days": 7,
        "savings_target": Decimal("1000000"),
        "fixed_expenses": Decimal("1400000"),
        "start_date": date(2026, 11, 1),
    }
    payload.update(overrides)
    return BudgetPlanCreateInput(**payload)


class TestAPlanShowsItsGoal:
    """A goal plan names its goal (ADR 0018); an ordinary plan names none."""

    def test_the_goal_of_a_goal_plan_is_read(self):
        assert _to_plan(_stored_plan(goal_id=7), ()).goal_id == 7

    @pytest.mark.parametrize("record", [_stored_plan(), _stored_plan(goal_id=None)])
    def test_a_plan_without_a_goal_names_none(self, record):
        assert _to_plan(record, ()).goal_id is None


class TestRpcErrorMapping:
    """The database error codes become the documented HTTP statuses."""

    def test_a_stale_plan_version_is_a_conflict(self):
        error = APIError(
            {"code": "40001", "message": "Kế hoạch đã thay đổi, hãy tải lại."}
        )
        translated = _rpc_error(error)
        assert translated.status == 409
        assert translated.message == "Kế hoạch đã thay đổi, hãy tải lại."

    def test_a_missing_plan_is_forbidden(self):
        error = APIError({"code": "42501", "message": "Kế hoạch không khả dụng."})
        translated = _rpc_error(error)
        assert translated.status == 403

    def test_a_duplicate_key_is_a_conflict(self):
        error = APIError({"code": "23505", "message": "duplicate key"})
        translated = _rpc_error(error)
        assert translated.status == 409

    def test_a_check_violation_is_unprocessable(self):
        error = APIError({"code": "23514", "message": "Tổng hạn mức vượt trụ cột"})
        translated = _rpc_error(error)
        assert translated.status == 422
        assert translated.message == "Tổng hạn mức vượt trụ cột"

    def test_an_invalid_parameter_is_unprocessable(self):
        error = APIError({"code": "22023", "message": "Thiếu idempotency key."})
        translated = _rpc_error(error)
        assert translated.status == 422

    def test_an_unknown_error_is_a_service_outage(self):
        error = APIError({"code": "57P01", "message": "admin shutdown"})
        translated = _rpc_error(error)
        assert translated.status == 503


class TestConfirmProposal:
    """The confirm RPC gets the proposal, the option and the tap, nothing else."""

    def test_only_the_proposal_reaches_the_rpc(self):
        rpc = _RpcQuery(
            result=_result(
                {
                    "plan_id": 42,
                    "plan_version": 3,
                    "proposal_id": "00000000-0000-4000-8000-000000000003",
                    "rebalanced": True,
                    "before": {"food": 60000},
                    "after": {"food": 33846.15},
                    "daily_allowance_before": 100000,
                    "daily_allowance_after": 42307.69,
                    "survival_floor": 10000,
                    "transaction_id": 9,
                    "warnings": ["wants đã bị cắt về 0 để hấp thụ khoản mua"],
                }
            )
        )
        client = _Client(rpc=rpc)
        proposal, key = uuid4(), uuid4()

        result = SupabaseBudgetPlanRepository(client, USER).confirm_proposal(
            proposal, "APPLY", 41, key
        )

        assert result.after == {"food": Decimal("33846.15")}
        assert result.transaction_id == 9
        assert client.rpc_payloads == [
            {
                "name": "confirm_budget_plan_proposal",
                "payload": {
                    "p_proposal_id": str(proposal),
                    "p_option_id": "APPLY",
                    "p_confirmation_message_id": 41,
                    "p_idempotency_key": str(key),
                },
            }
        ]

    def test_a_conflict_keeps_the_database_s_reason(self):
        rpc = _RpcQuery(
            error=APIError(
                {
                    "code": "PT409",
                    "message": "Đề xuất đã hết hạn, hãy xem lại phương án.",
                }
            )
        )
        repository = SupabaseBudgetPlanRepository(_Client(rpc=rpc), USER)

        with pytest.raises(TransactionError) as caught:
            repository.confirm_proposal(uuid4(), "APPLY", 41, uuid4())

        assert caught.value.status == 409
        assert caught.value.message == "Đề xuất đã hết hạn, hãy xem lại phương án."


def _days(first: dict, last: dict, days: int = 7) -> _Query:
    """The first and last day's rows of a stored plan, as the read returns them."""
    pillars = {"food": "needs", "transport": "needs", "lifestyle": "wants"}
    return _Query(
        result=_result(
            [
                {
                    "group_key": key,
                    "pillar": pillars[key],
                    "day_index": day,
                    "amount": amount,
                }
                for day, amounts in ((1, first), (days, last))
                for key, amount in amounts.items()
            ]
        )
    )


class TestPlanCreation:
    """Only the setup answers reach create_budget_plan (ADR 0017)."""

    def test_the_answers_reach_the_rpc_and_no_table_is_written(self):
        rpc = _RpcQuery(result=_result(_stored_plan(id=42)))
        days = _days(
            {"food": "480000.00", "transport": "120000.00", "lifestyle": "200000.00"},
            {"food": "480000.00", "transport": "120000.00", "lifestyle": "200000.00"},
        )
        client = _Client([days], rpc=rpc)

        stored = SupabaseBudgetPlanRepository(client, USER).create(_input())

        assert stored.id == 42
        # Only the stored plan's first and last day are read; nothing is written.
        assert client.requested == ["daily_allocations"]
        assert ("plan_id", 42) in days.filters
        assert ("day_index", (1, 7)) in days.filters
        assert client.rpc_payloads == [
            {
                "name": "create_budget_plan",
                "payload": {
                    "p_title": "Kế hoạch chi tiêu",
                    "p_total_income": "8000000",
                    "p_duration_days": 7,
                    "p_savings_target": "1000000",
                    "p_fixed_expenses": "1400000",
                    "p_survival_floor_override": None,
                    "p_food_ratio": 60,
                    "p_transport_ratio": 15,
                    "p_lifestyle_ratio": 25,
                    "p_start_date": "2026-11-01",
                    "p_idempotency_key": None,
                },
            }
        ]

    def test_create_without_a_stored_plan_is_a_conflict(self):
        repository = SupabaseBudgetPlanRepository(
            _Client(rpc=_RpcQuery(result=_result([]))), USER
        )

        with pytest.raises(TransactionError) as caught:
            repository.create(_input())

        assert caught.value.status == 409

    def test_the_groups_are_the_stored_rows_not_the_request_s(self):
        # Two requests raced on one key with different answers: the function
        # returns the plan the other request stored, so its rows, not these
        # answers, are the plan's groups.
        rpc = _RpcQuery(result=_result(_stored_plan(id=42)))
        days = _days(
            {"food": "1.67", "transport": "0.83", "lifestyle": "0.83"},
            {"food": "1.66", "transport": "0.84", "lifestyle": "0.84"},
        )
        lookup = _Query(result=_result([]))
        client = _Client([lookup, days], rpc=rpc)
        key = uuid4()

        stored = SupabaseBudgetPlanRepository(client, USER).create(
            _input(idempotency_key=key)
        )

        assert [
            (group.group_key, group.pillar, group.daily_amount, group.total_amount)
            for group in stored.groups
        ] == [
            ("food", "needs", Decimal("1.67"), Decimal("11.68")),
            ("transport", "needs", Decimal("0.83"), Decimal("5.82")),
            ("lifestyle", "wants", Decimal("0.83"), Decimal("5.82")),
        ]

    def test_a_one_day_plan_reads_its_single_day(self):
        rpc = _RpcQuery(result=_result(_stored_plan(id=42, duration_days=1)))
        one_day = {"food": "300", "transport": "75", "lifestyle": "125"}
        days = _days(one_day, one_day, days=1)
        client = _Client([days], rpc=rpc)

        stored = SupabaseBudgetPlanRepository(client, USER).create(
            _input(duration_days=1)
        )

        assert ("day_index", (1,)) in days.filters
        assert [(g.daily_amount, g.total_amount) for g in stored.groups] == [
            (Decimal("300"), Decimal("300")),
            (Decimal("75"), Decimal("75")),
            (Decimal("125"), Decimal("125")),
        ]

    def test_the_floor_override_and_the_key_reach_the_rpc(self):
        lookup = _Query(result=_result([]))
        same = {"food": "1", "transport": "1", "lifestyle": "1"}
        rpc = _RpcQuery(result=_result([_stored_plan()]))
        client = _Client([lookup, _days(same, same)], rpc=rpc)
        key = uuid4()

        SupabaseBudgetPlanRepository(client, USER).create(
            _input(survival_floor_override=Decimal("12345.67"), idempotency_key=key)
        )

        payload = client.rpc_payloads[0]["payload"]
        assert payload["p_survival_floor_override"] == "12345.67"
        assert payload["p_idempotency_key"] == str(key)

    def test_a_known_key_returns_the_stored_plan(self):
        lookup = _Query(result=_result([_stored_plan(id=42)]))
        groups = _Query(result=_result([]))
        client = _Client([lookup, groups], rpc=_RpcQuery())
        key = uuid4()

        stored = SupabaseBudgetPlanRepository(client, USER).create(
            _input(idempotency_key=key)
        )

        assert stored.id == 42
        # The lookup answered first: nothing reached the function.
        assert client.rpc_payloads == []

    def test_a_refused_plan_keeps_the_database_s_reason(self):
        rpc = _RpcQuery(
            error=APIError(
                {"code": "22023", "message": "Group ratios must add up to 100"}
            )
        )
        repository = SupabaseBudgetPlanRepository(_Client(rpc=rpc), USER)

        with pytest.raises(TransactionError) as caught:
            repository.create(_input())

        assert caught.value.status == 422
        assert caught.value.message == "Group ratios must add up to 100"


class TestPlanExpiry:
    """The database expires the owner's overdue plans on its own clock."""

    def test_expiry_is_the_database_s_and_takes_no_day(self):
        client = _Client(rpc=_RpcQuery(result=_result(2)))

        assert SupabaseBudgetPlanRepository(client, USER).expire_overdue() == 2
        assert client.rpc_payloads == [
            {"name": "expire_overdue_budget_plans", "payload": {}}
        ]
        assert client.requested == []

    def test_listing_open_plans_expires_the_overdue_ones_first(self):
        listing = _Query(result=_result([_stored_plan(id=2)]))
        # The batched read of the groups, then get()'s read for a plan
        # without rows on its day.
        client = _Client(
            [listing, _AllocationTable([]), _AllocationTable([])],
            rpc=_RpcQuery(result=_result(1)),
        )
        repository = SupabaseBudgetPlanRepository(client, USER)

        page = repository.list_plans(True, 30, 0)

        assert [call["name"] for call in client.rpc_payloads] == [
            "expire_overdue_budget_plans"
        ]
        assert ("status", ("ACTIVE", "REBALANCED")) in listing.filters
        assert [plan.id for plan in page["items"]] == [2]

    def test_listing_every_plan_changes_nothing(self):
        listing = _Query(result=_result([_stored_plan(id=1, status="EXPIRED")]))
        client = _Client([listing, _AllocationTable([]), _AllocationTable([])])
        repository = SupabaseBudgetPlanRepository(client, USER)

        page = repository.list_plans(False, 30, 0)

        # Only reads: the plans, then their groups; no function is called.
        assert client.requested == [
            "budget_plans",
            "daily_allocations",
            "daily_allocations",
        ]
        assert client.rpc_payloads == []
        assert page["items"][0].status == "EXPIRED"


class _AllocationTable:
    """``daily_allocations`` as PostgREST serves it: filtered, sorted and
    capped at its default 1000 rows per response."""

    MAX_ROWS = 1000

    def __init__(self, rows: list[dict]) -> None:
        self.rows = rows
        self.filters: list = []
        self.orders: list[tuple[str, bool]] = []
        self.row_limit = self.MAX_ROWS

    def select(self, columns="*", **kwargs):
        return self

    def eq(self, column, value):
        self.filters.append(lambda row: row.get(column, value) == value)
        return self

    def lte(self, column, value):
        self.filters.append(lambda row: row[column] <= value)
        return self

    def order(self, column, desc=False):
        self.orders.append((column, desc))
        return self

    def limit(self, count):
        self.row_limit = min(count, self.MAX_ROWS)
        return self

    def or_(self, filters):
        pairs = {
            (int(plan_id), day)
            for plan_id, day in re.findall(
                r"and\(plan_id\.eq\.(\d+),alloc_date\.eq\.([\d-]+)\)", filters
            )
        }
        assert pairs, filters
        self.filters.append(
            lambda row: (row.get("plan_id"), row["alloc_date"]) in pairs
        )
        return self

    def execute(self):
        rows = [row for row in self.rows if all(keep(row) for keep in self.filters)]
        for column, desc in reversed(self.orders):
            rows.sort(key=lambda row: row[column], reverse=desc)
        return _result(rows[: self.row_limit])


class TestCurrentAllocation:
    """A plan's groups are the allocation of today's Vietnam day, not day 1.

    A rebalance rewrites the days from today on, so the first day still holds
    the amounts the plan started with.
    """

    @staticmethod
    def _rows(days: int, rebalanced_from: int) -> list[dict]:
        start = date(2026, 11, 1)
        return [
            {
                "day_index": day,
                "alloc_date": (start + timedelta(days=day - 1)).isoformat(),
                "group_key": group,
                "pillar": pillar,
                "amount": amount if day < rebalanced_from else cut,
                "actual_spent": "0",
            }
            for day in range(1, days + 1)
            for group, pillar, amount, cut in (
                ("food", "needs", "480000.00", "450000.00"),
                ("transport", "needs", "120000.00", "120000.00"),
                ("lifestyle", "wants", "200000.00", "50000.00"),
            )
        ]

    def _repository(
        self,
        clock,
        days: int = 3,
        rebalanced_from: int = 3,
        duration_days: int | None = None,
        drop: tuple[tuple[int, str], ...] = (),
    ) -> SupabaseBudgetPlanRepository:
        rows = [
            row
            for row in self._rows(days, rebalanced_from)
            if (row["day_index"], row["group_key"]) not in drop
        ]
        plan = _stored_plan(duration_days=duration_days or days)
        client = _Client([_Query(result=_result([plan])), _AllocationTable(rows)])
        return SupabaseBudgetPlanRepository(client, USER, clock=clock)

    @staticmethod
    def _amounts(plan: BudgetPlan) -> dict[str, Decimal]:
        return {group.group_key: group.daily_amount for group in plan.groups}

    def test_the_groups_are_the_allocation_of_today(self):
        repository = self._repository(
            lambda: datetime(2026, 11, 3, 9, 0, tzinfo=LOCAL_TIMEZONE)
        )

        assert self._amounts(repository.get(42)) == {
            "food": Decimal("450000.00"),
            "transport": Decimal("120000.00"),
            "lifestyle": Decimal("50000.00"),
        }

    def test_half_past_eleven_in_vietnam_is_still_the_previous_day(self):
        # 2026-11-02 23:30 in Ho Chi Minh City, already 2026-11-02 16:30 UTC.
        repository = self._repository(lambda: datetime(2026, 11, 2, 16, 30, tzinfo=UTC))

        assert self._amounts(repository.get(42))["lifestyle"] == Decimal("200000.00")

    def test_half_past_midnight_in_vietnam_is_the_next_day(self):
        # 2026-11-03 00:30 in Ho Chi Minh City is still 2026-11-02 in UTC.
        repository = self._repository(lambda: datetime(2026, 11, 2, 17, 30, tzinfo=UTC))

        assert self._amounts(repository.get(42))["lifestyle"] == Decimal("50000.00")

    def test_a_plan_that_has_not_started_reads_its_first_day(self):
        repository = self._repository(
            lambda: datetime(2026, 10, 30, 9, 0, tzinfo=LOCAL_TIMEZONE)
        )

        assert self._amounts(repository.get(42))["lifestyle"] == Decimal("200000.00")

    def test_a_plan_after_its_last_day_shows_its_last_allocation(self):
        # The plan screen and a community share keep the last split shown.
        repository = self._repository(
            lambda: datetime(2026, 11, 20, 9, 0, tzinfo=LOCAL_TIMEZONE)
        )

        assert self._amounts(repository.get(42))["lifestyle"] == Decimal("50000.00")

    def test_a_day_without_rows_shows_the_allocation_still_in_effect(self):
        repository = self._repository(
            lambda: datetime(2026, 11, 5, 9, 0, tzinfo=LOCAL_TIMEZONE),
            duration_days=7,
        )

        assert self._amounts(repository.get(42))["lifestyle"] == Decimal("50000.00")

    def test_a_year_long_plan_beyond_the_row_cap_reads_today(self):
        # 365 days x 3 groups is 1095 rows. Day 340 is 2027-10-06; the plan
        # was rebalanced from that day on and today is day 350.
        repository = self._repository(
            lambda: datetime(2027, 10, 16, 9, 0, tzinfo=LOCAL_TIMEZONE),
            days=365,
            rebalanced_from=340,
        )

        assert self._amounts(repository.get(42))["lifestyle"] == Decimal("50000.00")


class _FilteredTable(_Query):
    """A table double that answers only the rows its filters select."""

    def __init__(self, rows: list[dict]):
        super().__init__()
        self.rows = rows

    def execute(self):
        rows = self.rows
        for column, *value in self.filters:
            if len(value) == 1:
                wanted = value[0]
                rows = [
                    row
                    for row in rows
                    if (row[column] in wanted if isinstance(wanted, tuple)
                        else row[column] == wanted)
                ]
        return _result(rows)


OTHER_USER = "22222222-2222-4222-8222-222222222222"


class TestEnvelopeCapacityIsMonthly:
    """Envelope limits are read for one month only, the month given."""

    @staticmethod
    def _repository() -> SupabaseBudgetPlanRepository:
        def budget(month: str, amount: str, user: str = USER) -> dict:
            return {
                "user_id": user,
                "category_id": 1,
                "pillar": None,
                "limit_amount": amount,
                "month_year": month,
            }

        budgets = [
            budget("2026-10-01", "900000.00"),
            budget("2026-11-01", "1800000.00"),
            budget("2026-12-01", "600000.00"),
            budget("2026-11-01", "5000000.00", user=OTHER_USER),
        ]
        categories = [{"id": 1, "pillar": "needs"}]
        return SupabaseBudgetPlanRepository(
            _Client([_FilteredTable(budgets), _FilteredTable(categories)]), USER
        )

    @pytest.mark.parametrize(
        ("day", "limit"),
        [
            (date(2026, 11, 1), Decimal("1800000.00")),
            (date(2026, 11, 30), Decimal("1800000.00")),
            (date(2026, 12, 5), Decimal("600000.00")),
        ],
        ids=["first-day", "last-day", "next-month"],
    )
    def test_only_the_month_of_the_day_given_counts(self, day, limit):
        capacity = self._repository().envelope_capacity(day)

        assert capacity["needs"].category_limit_total == limit
        assert capacity["needs"].funded is True
        assert all(
            capacity[pillar].category_limit_total == 0
            for pillar in ("wants", "culture", "unexpected")
        )

    def test_a_month_without_limits_funds_nothing(self):
        capacity = self._repository().envelope_capacity(date(2027, 1, 15))

        assert not any(entry.funded for entry in capacity.values())

    def test_capacity_combines_global_and_pillar_limits_and_ignores_unmapped_categories(
        self,
    ):
        budgets = [
            {
                "user_id": USER,
                "month_year": "2026-11-01",
                "category_id": None,
                "pillar": None,
                "limit_amount": "1000",
            },
            {
                "user_id": USER,
                "month_year": "2026-11-01",
                "category_id": None,
                "pillar": "needs",
                "limit_amount": "300",
            },
            {
                "user_id": USER,
                "month_year": "2026-11-01",
                "category_id": 7,
                "pillar": None,
                "limit_amount": "50",
            },
        ]
        categories = [{"id": 7, "pillar": None}]
        client = _Client([_FilteredTable(budgets), _FilteredTable(categories)])

        capacity = SupabaseBudgetPlanRepository(client, USER).envelope_capacity(
            date(2026, 11, 15)
        )

        assert capacity["needs"].pillar_envelope == Decimal("300")
        assert capacity["needs"].category_limit_total == 0
        assert all(entry.total_budget == Decimal("1000") for entry in capacity.values())


class TestGroupsOfOneDay:
    """The engine reads one day's allocation, complete or not at all."""

    @staticmethod
    def _repository(rows: list[dict]) -> SupabaseBudgetPlanRepository:
        return SupabaseBudgetPlanRepository(_Client([_AllocationTable(rows)]), USER)

    @staticmethod
    def _rows(day: str, groups=("food", "transport", "lifestyle")) -> list[dict]:
        pillars = {"food": "needs", "transport": "needs", "lifestyle": "wants"}
        return [
            {
                "day_index": 3,
                "alloc_date": day,
                "group_key": group,
                "pillar": pillars.get(group, "unexpected"),
                "amount": "100000.00",
                "actual_spent": "0",
            }
            for group in groups
        ]

    def test_a_complete_day_gives_its_groups(self):
        repository = self._repository(self._rows("2026-11-03"))

        groups = repository.groups_on(42, date(2026, 11, 3))

        assert [group.group_key for group in groups] == [
            "food",
            "lifestyle",
            "transport",
        ]

    def test_another_day_does_not_stand_in(self):
        repository = self._repository(self._rows("2026-11-03"))

        assert repository.groups_on(42, date(2026, 11, 5)) == ()

    def test_a_day_missing_a_group_has_no_allocation(self):
        repository = self._repository(
            self._rows("2026-11-03", groups=("food", "transport"))
        )

        assert repository.groups_on(42, date(2026, 11, 3)) == ()

    def test_a_group_outside_the_plan_is_left_out(self):
        repository = self._repository(
            self._rows("2026-11-03", groups=("food", "transport", "lifestyle", "other"))
        )

        groups = repository.groups_on(42, date(2026, 11, 3))

        assert "other" not in {group.group_key for group in groups}


def test_missing_plan_is_an_explicit_not_found():
    repository = SupabaseBudgetPlanRepository(
        _Client([_Query(result=_result([]))]), USER
    )

    with pytest.raises(TransactionError) as caught:
        repository.get(99)

    assert caught.value.status == 404


def test_empty_page_of_plans_does_not_read_daily_allocations():
    client = _Client()
    repository = SupabaseBudgetPlanRepository(client, USER)

    assert repository._shown_groups([]) == {}
    assert client.requested == []


class TestListedPlansShowTheirGroups:
    """A listed plan shows the groups get() shows for the same plan.

    Today is 2026-11-03. Plan 42 runs from 2026-11-01 for 7 days and was
    rebalanced from day 3; plan 43 ran from 2026-10-01 for 7 days; plan 44
    has no allocation rows at all.
    """

    TODAY = datetime(2026, 11, 3, 9, 0, tzinfo=LOCAL_TIMEZONE)

    @staticmethod
    def _rows() -> list[dict]:
        rows = []
        for plan_id, start, rebalanced_from in (
            (42, date(2026, 11, 1), 3),
            (43, date(2026, 10, 1), 8),
        ):
            for day in range(1, 8):
                for group, pillar, amount, cut in (
                    ("food", "needs", "480000.00", "450000.00"),
                    ("transport", "needs", "120000.00", "120000.00"),
                    ("lifestyle", "wants", "200000.00", "50000.00"),
                ):
                    rows.append(
                        {
                            "plan_id": plan_id,
                            "day_index": day,
                            "alloc_date": (start + timedelta(days=day - 1)).isoformat(),
                            "group_key": group,
                            "pillar": pillar,
                            "amount": amount if day < rebalanced_from else cut,
                            "actual_spent": "0",
                        }
                    )
        return rows

    @staticmethod
    def _records() -> list[dict]:
        return [
            _stored_plan(id=44, start_date="2026-11-02"),
            _stored_plan(id=43, start_date="2026-10-01", status="EXPIRED"),
            _stored_plan(id=42),
        ]

    def _listed(self, extra_tables: int = 1) -> tuple[dict, _Client]:
        tables = [_AllocationTable(self._rows()) for _ in range(1 + extra_tables)]
        client = _Client([_Query(result=_result(self._records())), *tables])
        repository = SupabaseBudgetPlanRepository(
            client, USER, clock=lambda: self.TODAY
        )
        page = repository.list_plans(False, 30, 0)
        return {plan.id: plan.groups for plan in page["items"]}, client

    def _detail(self, plan_id: int):
        record = next(row for row in self._records() if row["id"] == plan_id)
        client = _Client(
            [_Query(result=_result([record])), _AllocationTable(self._rows())]
        )
        repository = SupabaseBudgetPlanRepository(
            client, USER, clock=lambda: self.TODAY
        )
        return repository.get(plan_id).groups

    @pytest.mark.parametrize(
        "plan_id", [42, 43, 44], ids=["current", "expired", "empty"]
    )
    def test_the_list_and_the_detail_show_the_same_groups(self, plan_id):
        listed, _ = self._listed()

        assert listed[plan_id] == self._detail(plan_id)

    def test_the_current_plan_shows_today_s_rebalanced_groups(self):
        listed, _ = self._listed()

        assert {group.group_key: group.daily_amount for group in listed[42]} == {
            "food": Decimal("450000.00"),
            "lifestyle": Decimal("50000.00"),
            "transport": Decimal("120000.00"),
        }

    def test_the_expired_plan_shows_its_last_day(self):
        listed, _ = self._listed()

        assert len(listed[43]) == 3

    def test_plans_with_rows_share_one_read(self):
        # Only plan 44, which has no rows on its day, needs a read of its own.
        _, client = self._listed()

        assert client.requested == [
            "budget_plans",
            "daily_allocations",
            "daily_allocations",
        ]


class TestProposals:
    """The proposal row is written only through its function, as the user."""

    @staticmethod
    def _draft():
        from app.domain.budget_plan import ProposalDraft

        return ProposalDraft(
            plan_id=42,
            plan_version=3,
            source_revision=9,
            local_date=date(2026, 11, 5),
            amount=Decimal("100000"),
            options=[{"option_id": "CANCEL", "action": "CANCEL"}],
            digest="a" * 64,
            floor_acknowledgement_required=False,
            idempotency_key=uuid4(),
            request_fingerprint="b" * 64,
            group_key="lifestyle",
        )

    def test_a_user_without_a_revision_row_is_at_zero(self):
        query = _Query(result=_result([]))
        repository = SupabaseBudgetPlanRepository(_Client([query]), USER)

        assert repository.finance_revision() == 0
        assert ("user_id", USER) in query.filters

    def test_the_stored_revision_is_read(self):
        query = _Query(result=_result([{"revision": 12}]))
        repository = SupabaseBudgetPlanRepository(_Client([query]), USER)

        assert repository.finance_revision() == 12

    def test_the_function_gets_the_bindings_but_never_an_owner(self):
        rpc = _RpcQuery(
            result=_result(
                {
                    "id": "00000000-0000-4000-8000-000000000003",
                    "status": "ACTIVE",
                    "expires_at": "2026-11-05T03:10:00+00:00",
                    "user_id": USER,
                }
            )
        )
        client = _Client(rpc=rpc)
        draft = self._draft()

        stored = SupabaseBudgetPlanRepository(client, USER).create_proposal(draft)

        assert str(stored.id) == "00000000-0000-4000-8000-000000000003"
        call = client.rpc_payloads[0]
        assert call["name"] == "create_budget_plan_proposal"
        payload = call["payload"]
        assert payload["p_plan_version"] == 3
        assert payload["p_source_revision"] == 9
        assert payload["p_local_date"] == "2026-11-05"
        assert payload["p_amount"] == "100000"
        assert payload["p_idempotency_key"] == str(draft.idempotency_key)
        assert not any("user" in key for key in payload)
        assert not any(key.startswith("p_goal_") for key in payload)

    def test_a_goal_proposal_sends_the_reviewed_goal(self):
        rpc = _RpcQuery(
            result=_result(
                {
                    "id": "00000000-0000-4000-8000-000000000004",
                    "status": "ACTIVE",
                    "expires_at": "2026-11-05T03:10:00+00:00",
                }
            )
        )
        client = _Client(rpc=rpc)
        draft = self._draft().model_copy(
            update={
                "kind": "GOAL",
                "group_key": None,
                "goal_id": 7,
                "goal_name": "Đà Lạt",
                "goal_target_amount": Decimal("10000000.00"),
                "goal_current_amount": Decimal("0"),
                "goal_target_date": date(2027, 3, 31),
                "goal_saved_amount": Decimal("1891891.90"),
            }
        )

        SupabaseBudgetPlanRepository(client, USER).create_proposal(draft)

        payload = client.rpc_payloads[0]["payload"]
        assert payload["p_kind"] == "GOAL"
        assert payload["p_goal_id"] == 7
        assert payload["p_goal_name"] == "Đà Lạt"
        assert payload["p_goal_target_amount"] == "10000000.00"
        assert payload["p_goal_current_amount"] == "0"
        assert payload["p_goal_target_date"] == "2027-03-31"
        assert payload["p_goal_saved_amount"] == "1891891.90"

    def test_a_stale_revision_is_a_conflict(self):
        rpc = _RpcQuery(
            error=APIError({"code": "PT409", "message": "Dữ liệu đã thay đổi"})
        )
        repository = SupabaseBudgetPlanRepository(_Client(rpc=rpc), USER)

        with pytest.raises(TransactionError) as caught:
            repository.create_proposal(self._draft())

        assert caught.value.status == 409

    def test_a_proposal_rpc_without_a_row_is_a_conflict(self):
        repository = SupabaseBudgetPlanRepository(
            _Client(rpc=_RpcQuery(result=_result([]))), USER
        )

        with pytest.raises(TransactionError) as caught:
            repository.create_proposal(self._draft())

        assert caught.value.status == 409

    def test_a_confirmation_rpc_without_a_receipt_is_a_conflict(self):
        repository = SupabaseBudgetPlanRepository(
            _Client(rpc=_RpcQuery(result=_result([]))), USER
        )

        with pytest.raises(TransactionError) as caught:
            repository.confirm_proposal(uuid4(), "CANCEL", 19, uuid4())

        assert caught.value.status == 409


class TestSourceWallet:
    """The wallet of a purchase is read for its owner only (ADR 0014)."""

    def test_a_wallet_is_read_for_the_owner_only(self):
        row = {"id": 7, "name": "Tiền mặt", "is_archived": True}
        query = _Query(result=_result([row]))
        repository = SupabaseBudgetPlanRepository(_Client([query]), USER)

        wallet = repository.wallet(7)

        assert wallet == {"id": 7, "name": "Tiền mặt", "is_archived": True}
        assert ("user_id", USER) in query.filters
        assert ("id", 7) in query.filters

    def test_another_users_wallet_is_none(self):
        repository = SupabaseBudgetPlanRepository(
            _Client([_Query(result=_result([]))]), USER
        )

        assert repository.wallet(99) is None

    def test_only_the_owners_wallets_in_use_are_offered(self):
        query = _Query(result=_result([{"id": 7, "name": "Tiền mặt"}]))
        client = _Client([query])
        repository = SupabaseBudgetPlanRepository(client, USER)

        assert repository.wallets() == [{"id": 7, "name": "Tiền mặt"}]
        assert client.requested == ["accounts"]
        assert ("user_id", USER) in query.filters
        assert ("is_archived", False) in query.filters
