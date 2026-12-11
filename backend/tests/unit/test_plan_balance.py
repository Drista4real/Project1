"""Tests for the plan balance source that reads confirmed spending."""

import re
from collections.abc import Callable
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from typing import get_args

import httpx
import pytest
from supabase import Client, ClientOptions, create_client

import app.application.budget_plan as application_layer
from app.application.budget_plan import (
    UNSTABLE_DATA_MESSAGE,
    BudgetPlanService,
    InsufficientPlanData,
    PurchaseImpactService,
)
from app.domain.budget_plan import (
    LOCAL_TIMEZONE,
    BudgetPlan,
    EnvelopeCapacity,
    GroupRatios,
    ImpactLevel,
    PurchaseImpactRequest,
    compute_plan_totals,
    evaluate_purchase_impact,
)
from app.domain.transactions import TransactionError
from app.infrastructure.repositories.plan_balance import SupabasePlanBalanceSource

#: A preview moment inside the plan (day 10), so no test reads the real clock.
AS_OF = datetime(2026, 11, 10, 12, 0, tzinfo=LOCAL_TIMEZONE)

#: An expense moment inside the window, before the preview day.
_IN_WINDOW = "2026-11-05T03:00:00+00:00"


def _plan(**overrides) -> BudgetPlan:
    """A 30-day plan from 2026-11-01 with a 3,000,000 spendable budget."""
    totals = compute_plan_totals(
        total_income=Decimal("8000000"),
        fixed_expenses=Decimal("3000000"),
        savings_target=Decimal("2000000"),
        duration_days=30,
        group_ratios=GroupRatios(),
    )
    payload = {
        "id": 42,
        "title": "Kế hoạch chi tiêu",
        "status": "ACTIVE",
        "total_income": Decimal("8000000"),
        "duration_days": 30,
        "savings_target": Decimal("2000000"),
        "fixed_expenses": Decimal("3000000"),
        "start_date": date(2026, 11, 1),
        "spendable_budget": totals.spendable_budget,
        "daily_allowance": totals.daily_allowance,
        "survival_floor": totals.survival_floor,
        "plan_version": 1,
        "config_version": "budget-engine-v1",
        "groups": totals.groups,
    }
    payload.update(overrides)
    return BudgetPlan(**payload)


def _mock_client(handle: Callable[[httpx.Request], httpx.Response]) -> Client:
    """A Supabase client whose HTTP calls are answered by ``handle``."""
    return create_client(
        "https://example.supabase.co",
        "sb_publishable_example",
        options=ClientOptions(
            httpx_client=httpx.Client(transport=httpx.MockTransport(handle))
        ),
    )


def _client(allocations: list[dict], transactions: list[dict]) -> Client:
    """A client that returns the same rows whatever the filters are."""

    def handle(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path.endswith("/finance_revisions"):
            # No revision row yet: revision 0, the same before and after E.
            return httpx.Response(200, json=[])
        rows = allocations if path.endswith("/daily_allocations") else transactions
        # Every row fits the first page; a later page is empty. The count is
        # reported as PostgREST does when it is asked for.
        params = request.url.params
        later_page = "or" in params or params.get("offset", "0") != "0"
        page = [] if later_page else rows
        headers = {}
        if "count=exact" in request.headers.get("prefer", ""):
            headers["content-range"] = f"0-{len(page) - 1}/{len(page)}"
        return httpx.Response(200, json=page, headers=headers)

    return _mock_client(handle)


def _source(
    client: Client, clock: Callable[[], datetime] = lambda: AS_OF
) -> SupabasePlanBalanceSource:
    """The adapter for the owner, previewed at a fixed moment."""
    return SupabasePlanBalanceSource(client, "owner", clock=clock)


def _as_utc_session(value: str) -> datetime:
    """Read a timestamptz literal as Postgres does with ``TimeZone = UTC``.

    A literal without an offset, such as ``2026-11-01``, is midnight UTC; a
    literal with an offset or ``Z`` is that exact moment.
    """
    moment = datetime.fromisoformat(value)
    return moment if moment.tzinfo else moment.replace(tzinfo=UTC)


#: The keyset cursor the adapter sends: rows after (transaction_date, id).
_KEYSET = re.compile(
    r'\(transaction_date\.gt\."(?P<moment>[^"]+)",'
    r'and\(transaction_date\.eq\."(?P=moment)",id\.gt\.(?P<id>\d+)\)\)'
)


class UtcSessionPostgrest:
    """A PostgREST stand-in whose database session runs with TimeZone = UTC.

    It applies the ``user_id``, ``transaction_type`` and ``transaction_date``
    filters of each request to its rows, sorts by ``order``, pages with
    ``offset`` and ``limit``, caps a response at PostgREST's default 1000
    rows, reports the exact count when asked, and records every read of
    ``transactions``. Only the plans in ``allocated_plans`` have daily
    allocation rows. ``revision`` is the owner's finance revision; a write a
    test makes while E is read raises it, as the triggers do.
    """

    MAX_ROWS = 1000

    def __init__(
        self,
        transactions: list[dict],
        send_count: bool = True,
        allocated_plans: tuple[int, ...] = (42,),
    ) -> None:
        self.transactions = transactions
        self.send_count = send_count
        self.allocated_plans = allocated_plans
        self.reads: list[httpx.QueryParams] = []
        self.revision = 0
        self.revision_reads = 0

    def handle(self, request: httpx.Request) -> httpx.Response:
        """Answer one request the way the database would."""
        if request.url.path.endswith("/finance_revisions"):
            self.revision_reads += 1
            return httpx.Response(200, json=[{"revision": self.revision}])
        if request.url.path.endswith("/daily_allocations"):
            plan_id = request.url.params.get("plan_id", "").removeprefix("eq.")
            allocated = plan_id in {str(plan) for plan in self.allocated_plans}
            return httpx.Response(200, json=[{"day_index": 1}] if allocated else [])
        params = request.url.params
        self.reads.append(params)
        kept = [row for row in self.transactions if self._matches(row, params)]
        for term in reversed(params.get("order", "").split(",")):
            if term:
                column, _, direction = term.partition(".")
                kept.sort(
                    key=lambda row, column=column: self._sort_key(row, column),
                    reverse=direction.startswith("desc"),
                )
        offset = int(params.get("offset", 0))
        limit = min(int(params.get("limit", self.MAX_ROWS)), self.MAX_ROWS)
        page = kept[offset : offset + limit]
        headers = {}
        if self.send_count and "count=exact" in request.headers.get("prefer", ""):
            end = offset + len(page) - 1
            headers["content-range"] = f"{offset}-{end}/{len(kept)}"
        return httpx.Response(200, json=page, headers=headers)

    @staticmethod
    def _sort_key(row: dict, column: str):
        if column == "transaction_date":
            return _as_utc_session(row[column])
        return row.get(column, 0)

    @staticmethod
    def _matches(row: dict, params: httpx.QueryParams) -> bool:
        """Apply the equality and date filters of a request to one row."""
        for column in ("user_id", "transaction_type"):
            wanted = params.get(column)
            default = "owner" if column == "user_id" else "expense"
            if wanted and row.get(column, default) != wanted.removeprefix("eq."):
                return False
        moment = _as_utc_session(row["transaction_date"])
        created = params.get("created_at")
        if created and "created_at" in row:
            # E sends no created_at bound (ADR 0013); one sent is applied as
            # the database would, so bringing it back changes R visibly.
            operator, _, value = created.partition(".")
            assert operator == "lte"
            if _as_utc_session(row["created_at"]) > _as_utc_session(value):
                return False
        cursor = params.get("or")
        if cursor:
            after = _KEYSET.fullmatch(cursor)
            assert after, cursor
            last = _as_utc_session(after["moment"])
            if not (moment > last or (moment == last and row["id"] > int(after["id"]))):
                return False
        for bound in params.get_list("transaction_date"):
            operator, _, value = bound.partition(".")
            limit = _as_utc_session(value)
            if operator == "gte" and not moment >= limit:
                return False
            if operator == "lt" and not moment < limit:
                return False
        return True

    def client(self) -> Client:
        """A Supabase client wired to this stand-in."""
        return _mock_client(self.handle)


def _expense(utc_moment: str, amount: str = "500000.00") -> dict:
    """A ledger expense stored at a UTC moment, as timestamptz returns it."""
    return {
        "amount": amount,
        "fixed_expense_plan_id": None,
        "transaction_date": utc_moment,
    }


class TestPlanBalanceSource:
    """The remaining amount comes from real spending, never an estimate."""

    def test_remaining_is_the_grant_minus_recorded_spending(self):
        source = _source(
            _client(
                allocations=[{"day_index": 1}],
                transactions=[{"amount": "500000.00", "transaction_date": _IN_WINDOW}],
            )
        )
        remaining = source.remaining_balance(_plan(), 3)
        assert remaining == Decimal("2500000.00")

    def test_a_plan_without_allocations_has_no_known_balance(self):
        source = _source(_client(allocations=[], transactions=[]))
        assert source.remaining_balance(_plan(), 3) is None

    def test_a_day_outside_the_plan_has_no_known_balance(self):
        source = _source(_client(allocations=[{"day_index": 1}], transactions=[]))
        assert source.remaining_balance(_plan(), 31) is None
        assert source.remaining_balance(_plan(), 0) is None

    def test_spending_beyond_the_grant_is_kept_negative(self):
        source = _source(
            _client(
                allocations=[{"day_index": 1}],
                transactions=[{"amount": "9000000.00", "transaction_date": _IN_WINDOW}],
            )
        )
        remaining = source.remaining_balance(_plan(), 3)
        assert isinstance(remaining, Decimal)
        assert remaining == Decimal("-6000000.00")

    def test_a_negative_remaining_balance_is_critical_danger(self):
        source = _source(
            _client(
                allocations=[{"day_index": 1}],
                transactions=[{"amount": "9000000.00", "transaction_date": _IN_WINDOW}],
            )
        )
        plan = _plan()
        impact = evaluate_purchase_impact(
            plan=plan,
            current_day=10,
            amount=Decimal("100000"),
            remaining_balance=source.remaining_balance(plan, 10),
        )
        assert impact.level == "CRITICAL_DANGER"
        assert impact.daily_allowance_after < 0

    def test_the_impact_levels_are_unchanged(self):
        assert set(get_args(ImpactLevel)) == {
            "SAFE",
            "WARNING_REBALANCE_NEEDED",
            "CRITICAL_DANGER",
            "INSUFFICIENT_DATA",
        }

    def test_a_marked_fixed_expense_of_this_plan_is_exempted(self):
        source = _source(
            _client(
                allocations=[{"day_index": 1}],
                transactions=[
                    {
                        "amount": "400000.00",
                        "fixed_expense_plan_id": None,
                        "transaction_date": _IN_WINDOW,
                    },
                    {
                        "amount": "2500000.00",
                        "fixed_expense_plan_id": 42,
                        "transaction_date": _IN_WINDOW,
                    },
                ],
            )
        )
        assert source.remaining_balance(_plan(), 3) == Decimal("2600000.00")

    def test_a_fixed_expense_marked_for_another_plan_still_counts(self):
        source = _source(
            _client(
                allocations=[{"day_index": 1}],
                transactions=[
                    {
                        "amount": "400000.00",
                        "fixed_expense_plan_id": None,
                        "transaction_date": _IN_WINDOW,
                    },
                    {
                        "amount": "2500000.00",
                        "fixed_expense_plan_id": 7,
                        "transaction_date": _IN_WINDOW,
                    },
                ],
            )
        )
        assert source.remaining_balance(_plan(), 3) == Decimal("100000.00")

    def test_a_marker_dated_before_the_plan_is_not_exempted(self):
        inside = [
            _expense("2026-11-02T08:00:00+00:00", "400000.00"),
            {
                **_expense("2026-11-02T09:00:00+00:00", "2500000.00"),
                "fixed_expense_plan_id": 42,
            },
        ]
        before_start = {
            **_expense("2026-10-31T09:00:00+00:00", "1000000.00"),
            "fixed_expense_plan_id": 42,
        }

        without = _source(UtcSessionPostgrest(inside).client())
        with_marker = _source(UtcSessionPostgrest([*inside, before_start]).client())
        # E = 2.9M - min(2.5M, 3M) = 400k; counting the earlier row would
        # give 3.9M - min(3.5M, 3M) = 900k and a remainder of 2.1M.
        assert without.remaining_balance(_plan(), 3) == Decimal("2600000.00")
        assert with_marker.remaining_balance(_plan(), 3) == Decimal("2600000.00")

    def test_the_window_reads_only_expenses_of_the_owner(self):
        database = UtcSessionPostgrest([])
        _source(database.client()).remaining_balance(_plan(), 3)

        (params,) = database.reads
        assert params.get_list("user_id") == ["eq.owner"]
        assert params.get_list("transaction_type") == ["eq.expense"]


class TestSpendingBeyondTheRowCap:
    """E sums every expense of the window, past PostgREST's 1000-row cap."""

    @staticmethod
    def _expenses(count: int) -> list[dict]:
        # One 1,000 expense a minute from 2026-11-02 00:00 in Vietnam.
        start = datetime(2026, 11, 1, 17, 0, tzinfo=UTC)
        return [
            {
                **_expense((start + timedelta(minutes=index)).isoformat(), "1000.00"),
                "id": index + 1,
            }
            for index in range(count)
        ]

    @pytest.mark.parametrize(
        ("count", "pages", "remaining"),
        [(1001, 2, "1999000.00"), (2001, 3, "999000.00")],
    )
    def test_every_page_of_expenses_is_read(self, count, pages, remaining):
        database = UtcSessionPostgrest(self._expenses(count))

        balance = _source(database.client()).remaining_balance(_plan(), 10)

        assert balance == Decimal(remaining)
        assert len(database.reads) == pages
        assert database.reads[0].get("or") is None
        assert all(read.get("or") for read in database.reads[1:])

    def test_without_a_count_the_pages_are_read_until_one_is_empty(self):
        database = UtcSessionPostgrest(self._expenses(1001), send_count=False)

        balance = _source(database.client()).remaining_balance(_plan(), 10)

        assert balance == Decimal("1999000.00")
        # Without a count the pages go on until one is empty: the third.
        assert len(database.reads) == 3

    def test_the_pages_follow_a_deterministic_order(self):
        database = UtcSessionPostgrest(self._expenses(1001))

        _source(database.client()).remaining_balance(_plan(), 10)

        assert {read.get("order") for read in database.reads} == {
            "transaction_date.asc,id.asc"
        }

    def test_a_marker_on_a_later_page_is_exempted(self):
        expenses = self._expenses(1001)
        expenses[-1] = {
            **expenses[-1],
            "amount": "2500000.00",
            "fixed_expense_plan_id": 42,
        }
        database = UtcSessionPostgrest(expenses)

        balance = _source(database.client()).remaining_balance(_plan(), 10)

        # E = 1000 x 1,000 + 2,500,000 - min(2,500,000, 3,000,000).
        assert balance == Decimal("2000000.00")

    def test_backdated_insert_between_pages_has_a_coherent_balance(self):
        expenses = self._expenses(1001)
        inserted = {
            **_expense(expenses[499]["transaction_date"], "2000.00"),
            "id": 1002,
        }

        class InsertingPostgrest(UtcSessionPostgrest):
            def handle(self, request: httpx.Request) -> httpx.Response:
                response = super().handle(request)
                if request.url.path.endswith("/transactions") and len(self.reads) == 1:
                    self.transactions.append(inserted)
                return response

        database = InsertingPostgrest(expenses)

        balance = _source(database.client()).remaining_balance(_plan(), 10)

        # A coherent read either precedes the insertion (E = 1,001,000)
        # or includes it once (E = 1,003,000). Offset pagination instead
        # duplicates row 1,000 and misses the new 2,000 expense (E = 1,002,000).
        assert balance in {Decimal("1999000.00"), Decimal("1997000.00")}


def _revision_plans(database: "UtcSessionPostgrest", plan: BudgetPlan | None = None):
    """A one-plan store reading its finance revision from ``database``."""

    class Plans(_OnePlanRepository):
        def finance_revision(self) -> int:
            database.revision_reads += 1
            return database.revision

    return Plans(plan or _plan())


def _simulate(repository, source, amount: str = "100000"):
    """Simulate on day 10 of plan 42, the day of AS_OF."""
    return PurchaseImpactService(
        repository, balance_source=source, today=lambda: AS_OF.date()
    ).simulate(
        PurchaseImpactRequest(plan_id=42, current_day=10, amount=Decimal(amount))
    )


class TestOneSnapshotForEveryPage:
    """The pages of E agree through the finance revision, not created_at.

    The 1001 expenses of 1,000 run one a minute from 2026-11-02 00:00 in
    Vietnam. A 2,000 expense backdated to row 500, before the cursor of the
    first page, is inserted while that page is read and raises the revision
    as the triggers do. Keyset paging alone misses it (E = 1,001,000); the
    service reads the revision around all its inputs, sees the write and
    reads them again, counting it once (E = 1,003,000) whatever its
    created_at says. The adapter itself reads no revision.
    """

    @staticmethod
    def _inserting(
        created_at: datetime, every_read: bool = False
    ) -> UtcSessionPostgrest:
        expenses = TestSpendingBeyondTheRowCap._expenses(1001)
        backdated = expenses[499]["transaction_date"]

        class InsertingPostgrest(UtcSessionPostgrest):
            def handle(self, request: httpx.Request) -> httpx.Response:
                response = super().handle(request)
                first_page = "or" not in request.url.params
                inserted = len(self.transactions) > 1001
                if (
                    request.url.path.endswith("/transactions")
                    and first_page
                    and (every_read or not inserted)
                ):
                    self.transactions.append(
                        {
                            **_expense(backdated, "2000.00"),
                            "id": 1002 + len(self.transactions) - 1001,
                            "created_at": created_at.isoformat(),
                        }
                    )
                    self.revision += 1
                return response

        return InsertingPostgrest(expenses)

    @pytest.mark.parametrize(
        "created_at",
        [AS_OF + timedelta(minutes=1), AS_OF - timedelta(minutes=1)],
        ids=["created-after-the-moment", "created-before-the-moment"],
    )
    def test_an_insert_between_pages_is_read_again_and_counted_once(self, created_at):
        database = self._inserting(created_at)

        result = _simulate(_revision_plans(database), _source(database.client()))

        assert result.remaining_balance == Decimal("1997000.00")
        # One read that moved, one that held: a revision before and after each.
        assert database.revision_reads == 4

    def test_the_inputs_are_refused_when_writes_keep_landing(self):
        database = self._inserting(AS_OF, every_read=True)

        with pytest.raises(InsufficientPlanData) as caught:
            _simulate(_revision_plans(database), _source(database.client()))

        # Three reads, each overtaken by a write: the same INSUFFICIENT_DATA
        # code, with a message that says the data is moving.
        assert caught.value.code == "INSUFFICIENT_DATA"
        assert caught.value.message == UNSTABLE_DATA_MESSAGE
        assert database.revision_reads == 6

    def test_no_page_carries_a_created_at_bound_and_the_adapter_reads_no_revision(
        self,
    ):
        database = UtcSessionPostgrest(TestSpendingBeyondTheRowCap._expenses(2001))

        _source(database.client()).remaining_balance(_plan(), 10)

        assert len(database.reads) == 3
        assert all(read.get("created_at") is None for read in database.reads)
        assert database.revision_reads == 0


class TestARebalanceAmongTheReads:
    """A rebalance commits after the plan is read and before E is.

    It halves today's groups and the daily allowance, bumps the plan
    version and records its 600,000 purchase, raising the revision once.
    Simulation and review must answer for the state after it, exactly as
    when nothing raced them, or refuse; never the old plan with the new E.
    """

    @staticmethod
    def _rebalanced(plan: BudgetPlan) -> BudgetPlan:
        return plan.model_copy(
            update={
                "daily_allowance": plan.daily_allowance / 2,
                "plan_version": plan.plan_version + 1,
                "groups": tuple(
                    group.model_copy(
                        update={
                            "daily_amount": group.daily_amount / 2,
                            "total_amount": group.total_amount / 2,
                        }
                    )
                    for group in plan.groups
                ),
            }
        )

    def _racing(self, rebalances: int):
        """A store whose first ``rebalances`` reads of the groups race one."""
        database = UtcSessionPostgrest([])
        rebalanced = self._rebalanced

        class Racing(_OnePlanRepository):
            def __init__(self) -> None:
                super().__init__(_plan())
                self.left = rebalances

            def finance_revision(self) -> int:
                return database.revision

            def groups_on(self, plan_id: int, day: date):
                groups = self.plan.groups
                if self.left:
                    # The groups were read; the rebalance commits right after.
                    self.left -= 1
                    self.plan = rebalanced(self.plan)
                    database.transactions.append(
                        {
                            **_expense("2026-11-09T03:00:00+00:00", "600000.00"),
                            "id": len(database.transactions) + 1,
                            "created_at": AS_OF.isoformat(),
                        }
                    )
                    database.revision += 1
                return groups

        return Racing(), database

    def test_the_simulation_answers_for_the_state_after_the_rebalance(self):
        repository, database = self._racing(rebalances=1)

        result = _simulate(repository, _source(database.client()))

        settled = _simulate(
            _OnePlanRepository(repository.plan), _source(database.client())
        )
        assert result == settled
        assert result.daily_allowance_now == repository.plan.daily_allowance
        assert result.remaining_balance == Decimal("2400000.00")

    def test_the_review_answers_for_the_state_after_the_rebalance(self):
        repository, database = self._racing(rebalances=1)

        def review(store):
            return BudgetPlanService(
                store,
                balance_source=_source(database.client()),
                today=lambda: AS_OF.date(),
            ).review_rebalance(42, Decimal("100000"))

        raced = review(repository)

        assert raced == review(_OnePlanRepository(repository.plan))
        assert raced.plan.plan_version == repository.plan.plan_version

    def test_a_rebalance_on_every_read_is_refused(self):
        repository, database = self._racing(rebalances=10)

        with pytest.raises(InsufficientPlanData) as caught:
            _simulate(repository, _source(database.client()))

        assert caught.value.message == UNSTABLE_DATA_MESSAGE


class TestPlanWindowInHoChiMinhTime:
    """E is read from 00:00 of the start day in Vietnam up to the preview.

    The database session runs with ``TimeZone = UTC``, so a bare date sent
    as a bound would mean 07:00 in Ho Chi Minh City.
    """

    def test_an_expense_at_half_past_midnight_on_the_first_day_counts(self):
        # 2026-11-01 00:30 in Ho Chi Minh City.
        database = UtcSessionPostgrest([_expense("2026-10-31T17:30:00+00:00")])
        remaining = _source(database.client()).remaining_balance(_plan(), 3)
        assert remaining == Decimal("2500000.00")

    def test_the_start_is_inclusive_and_the_preview_is_exclusive_to_a_microsecond(
        self,
    ) -> None:
        """Only a row inside the exact half-open window reduces the balance."""
        database = UtcSessionPostgrest(
            [
                _expense("2026-10-31T16:59:59.999999+00:00", "100000.00"),
                _expense("2026-10-31T17:00:00+00:00", "200000.00"),
                _expense("2026-10-31T17:00:00.000001+00:00", "400000.00"),
            ]
        )
        preview = datetime(2026, 11, 1, 0, 0, 0, 1, tzinfo=LOCAL_TIMEZONE)

        remaining = _source(database.client(), lambda: preview).remaining_balance(
            _plan(), 1
        )

        assert remaining == Decimal("2800000.00")
        assert database.reads[0].get_list("transaction_date") == [
            "gte.2026-10-31T17:00:00Z",
            "lt.2026-10-31T17:00:00.000001Z",
        ]

    def test_fixed_expense_cap_uses_only_rows_inside_the_local_window(self) -> None:
        """A marker outside the window cannot consume this plan's exemption."""
        database = UtcSessionPostgrest(
            [
                {
                    **_expense("2026-10-31T16:59:59+00:00", "2000000.00"),
                    "fixed_expense_plan_id": 42,
                },
                {
                    **_expense("2026-10-31T17:00:00+00:00", "3500000.00"),
                    "fixed_expense_plan_id": 42,
                },
                {
                    **_expense("2026-11-01T04:00:00+00:00", "200000.00"),
                    "fixed_expense_plan_id": 7,
                },
                {
                    **_expense("2026-11-10T05:00:00+00:00", "1000000.00"),
                    "fixed_expense_plan_id": 42,
                },
            ]
        )

        remaining = _source(database.client()).remaining_balance(_plan(), 1)

        assert remaining == Decimal("2300000.00")

    def test_an_expense_late_the_night_before_the_plan_does_not_count(self):
        # 2026-10-31 23:30 in Ho Chi Minh City, the day before the plan.
        database = UtcSessionPostgrest([_expense("2026-10-31T16:30:00+00:00")])
        remaining = _source(database.client()).remaining_balance(_plan(), 3)
        assert remaining == Decimal("3000000.00")

    def test_an_expense_at_half_past_eleven_belongs_to_its_own_day(self):
        # 2026-11-05 23:30 in Ho Chi Minh City is still day 5 of the plan.
        database = UtcSessionPostgrest([_expense("2026-11-05T16:30:00+00:00")])
        late_on_day_5 = datetime(2026, 11, 5, 23, 45, tzinfo=LOCAL_TIMEZONE)
        early_on_day_5 = datetime(2026, 11, 5, 23, 15, tzinfo=LOCAL_TIMEZONE)

        counted = _source(database.client(), lambda: late_on_day_5)
        not_yet = _source(database.client(), lambda: early_on_day_5)
        assert counted.remaining_balance(_plan(), 5) == Decimal("2500000.00")
        assert not_yet.remaining_balance(_plan(), 5) == Decimal("3000000.00")

    def test_an_expense_just_after_the_preview_does_not_count(self):
        # AS_OF is 2026-11-10 12:00 in Ho Chi Minh City (05:00 UTC).
        database = UtcSessionPostgrest(
            [
                _expense("2026-11-10T04:59:59+00:00", "300000.00"),
                _expense("2026-11-10T05:00:01+00:00", "700000.00"),
            ]
        )
        remaining = _source(database.client()).remaining_balance(_plan(), 10)
        assert remaining == Decimal("2700000.00")

    def test_an_expense_after_the_plan_ends_does_not_count(self):
        # The plan ends at 2026-12-01 00:00 in Ho Chi Minh City.
        database = UtcSessionPostgrest(
            [
                _expense("2026-11-30T16:30:00+00:00", "300000.00"),
                _expense("2026-11-30T17:30:00+00:00", "700000.00"),
            ]
        )
        after_the_plan = datetime(2026, 12, 15, 9, 0, tzinfo=LOCAL_TIMEZONE)
        source = _source(database.client(), lambda: after_the_plan)
        assert source.remaining_balance(_plan(), 30) == Decimal("2700000.00")

    def test_a_preview_before_the_plan_starts_reads_no_spending(self):
        database = UtcSessionPostgrest([_expense("2026-10-31T16:30:00+00:00")])
        before_the_plan = datetime(2026, 10, 31, 20, 0, tzinfo=LOCAL_TIMEZONE)
        source = _source(database.client(), lambda: before_the_plan)

        assert source.remaining_balance(_plan(), 1) == Decimal("3000000.00")
        assert database.reads == []

    def test_a_clock_without_a_timezone_is_rejected(self):
        database = UtcSessionPostgrest([])
        source = _source(database.client(), lambda: datetime(2026, 11, 10, 12, 0))
        with pytest.raises(ValueError):
            source.remaining_balance(_plan(), 10)

    def test_the_bounds_sent_are_moments_with_a_timezone(self):
        database = UtcSessionPostgrest([])
        _source(database.client()).remaining_balance(_plan(), 10)

        (params,) = database.reads
        filters = params.get_list("transaction_date")
        bounds = dict(bound.partition(".")[::2] for bound in filters)
        start = datetime.fromisoformat(bounds["gte"])
        end = datetime.fromisoformat(bounds["lt"])
        assert start.tzinfo is not None and end.tzinfo is not None
        assert start == datetime(2026, 11, 1, 0, 0, tzinfo=LOCAL_TIMEZONE)
        assert end == AS_OF


@pytest.mark.parametrize("day_index", [1, 15, 30])
def test_every_day_of_the_plan_reports_a_known_balance(day_index):
    source = _source(_client(allocations=[{"day_index": 1}], transactions=[]))
    remaining = source.remaining_balance(_plan(), day_index)
    assert remaining == Decimal("3000000.00")


class _OnePlanRepository:
    """A plan store holding one current plan without envelope limits."""

    def __init__(self, plan: BudgetPlan) -> None:
        self.plan = plan

    def get(self, plan_id: int) -> BudgetPlan:
        return self.plan

    def groups_on(self, plan_id: int, day: date):
        return self.plan.groups

    def list_plans(self, active_only, limit, offset) -> dict:
        return {"items": [self.plan], "total": 1}

    def finance_revision(self) -> int:
        # No write lands while a test reads, so the revision never moves.
        return 0

    def envelope_capacity(self, month: date) -> dict[str, EnvelopeCapacity]:
        return {
            pillar: EnvelopeCapacity(pillar=pillar)
            for pillar in ("needs", "wants", "culture", "unexpected")
        }


class TestProposalThroughTheLedgerAdapter:
    """The proposal reads E with the simulation's own window and exemption.

    On day 5 at noon, n = 26 for the 3,000,000 plan.
    """

    @staticmethod
    def _propose(transactions: list[dict], amount: str = "100000"):
        clock = datetime(2026, 11, 5, 12, 0, tzinfo=LOCAL_TIMEZONE)
        source = _source(UtcSessionPostgrest(transactions).client(), lambda: clock)
        service = BudgetPlanService(
            _OnePlanRepository(_plan()),
            balance_source=source,
            today=lambda: date(2026, 11, 5),
        )
        return service.propose(42, 5, Decimal(amount))

    def test_marked_fixed_expenses_beyond_the_plan_still_count(self):
        # M = 3,500,000 against fixed expenses of 3,000,000: the 500,000
        # excess plus 100,000 of ordinary spending give E = 600,000.
        proposal = self._propose(
            [
                {
                    **_expense("2026-11-02T03:00:00+00:00", "3500000.00"),
                    "fixed_expense_plan_id": 42,
                },
                _expense("2026-11-03T03:00:00+00:00", "100000.00"),
            ]
        )

        # A = 2,400,000 - 100,000 over 26 days.
        assert proposal.daily_allowance_after == Decimal("88461.54")

    def test_half_past_eleven_the_night_before_the_plan_is_not_spending(self):
        # 2026-10-31 23:30 and 2026-11-01 23:30 in Ho Chi Minh City.
        proposal = self._propose(
            [
                _expense("2026-10-31T16:30:00+00:00", "1000000.00"),
                _expense("2026-11-01T16:30:00+00:00", "200000.00"),
            ],
            amount="500000",
        )

        # E = 200,000: A = 2,300,000 over 26 days. Counting the night before
        # would give 50,000 and the day ratio (2,600,000 - 500,000) / 26.
        assert proposal.daily_allowance_after == Decimal("88461.54")


class _OpenPlans(_OnePlanRepository):
    """An owner's open plans; the services choose the current one."""

    def __init__(self, plans: list[BudgetPlan]) -> None:
        self.plans = {plan.id: plan for plan in plans}

    def get(self, plan_id: int) -> BudgetPlan:
        return self.plans[plan_id]

    def groups_on(self, plan_id: int, day: date):
        return self.plans[plan_id].groups

    def list_plans(self, active_only, limit, offset) -> dict:
        return {"items": list(self.plans.values()), "total": len(self.plans)}


class TestSimulationAndProposalReadOneLedgerE:
    """Both paths read the same E from the ledger on day 5 at noon (n = 26).

    Spending on pace, 400,000 over four days, leaves the day ratio's
    3,000,000 x 26 / 30 = 2,600,000; the ledger decides R otherwise.
    """

    TODAY = date(2026, 11, 5)
    CLOCK = datetime(2026, 11, 5, 12, 0, tzinfo=LOCAL_TIMEZONE)
    PRICE = Decimal("100000")

    def _both(self, source: SupabasePlanBalanceSource | None, repository=None):
        """Simulate and propose the same purchase on plan 42 from one source."""
        repository = repository or _OnePlanRepository(_plan())
        simulated = PurchaseImpactService(
            repository, balance_source=source, today=lambda: self.TODAY
        ).simulate(PurchaseImpactRequest(plan_id=42, current_day=5, amount=self.PRICE))
        proposed = BudgetPlanService(
            repository, balance_source=source, today=lambda: self.TODAY
        ).propose(42, 5, self.PRICE)
        return simulated, proposed

    def _run(self, transactions: list[dict]):
        """Both paths against one ledger stand-in, previewed at CLOCK."""
        source = _source(UtcSessionPostgrest(transactions).client(), lambda: self.CLOCK)
        return self._both(source)

    def _spread_r(self, proposed) -> Decimal:
        """R as the proposal spreads it: A = R - P over n days plus the rest."""
        spread = (
            proposed.daily_allowance_after * proposed.remaining_days
            + proposed.unallocated_amount
        )
        return spread + self.PRICE

    @pytest.mark.parametrize(
        ("transactions", "remaining", "daily_after", "unallocated"),
        [
            # E = 100,000: R = 3,000,000 - 100,000 = 2,900,000, A = 2,800,000.
            # A covers today's 100,000 x 26 = 2,600,000: no cut, and
            # 2,800,000 - 2,600,000 = 200,000 is left unallocated.
            pytest.param(
                [_expense("2026-11-02T03:00:00+00:00", "100000.00")],
                "2900000.00",
                "100000.00",
                "200000.00",
                id="below-pace",
            ),
            # E = 600,000 + 400,000: R = 3,000,000 - 1,000,000 = 2,000,000 and
            # A = 1,900,000: 1,900,000 / 26 = 73,076.923... gives 73,076.92,
            # and 1,900,000 - 73,076.92 x 26 = 0.08 is left.
            pytest.param(
                [
                    _expense("2026-11-02T03:00:00+00:00", "600000.00"),
                    _expense("2026-11-04T03:00:00+00:00", "400000.00"),
                ],
                "2000000.00",
                "73076.92",
                "0.08",
                id="above-pace",
            ),
        ],
    )
    def test_spending_off_pace_is_read_from_the_ledger(
        self, transactions, remaining, daily_after, unallocated
    ):
        simulated, proposed = self._run(transactions)

        assert simulated.remaining_balance == Decimal(remaining)
        assert proposed.daily_allowance_after == Decimal(daily_after)
        assert proposed.unallocated_amount == Decimal(unallocated)
        assert self._spread_r(proposed) == simulated.remaining_balance

    @pytest.mark.parametrize(
        ("marked", "remaining", "daily_after", "unallocated"),
        [
            # M < F: the whole 2,500,000 is exempted, E = 400,000. A = 2,500,000:
            # 2,500,000 / 26 = 96,153.846... gives 96,153.85, and
            # 2,500,000 - 96,153.85 x 26 = -0.10.
            pytest.param(
                "2500000.00", "2600000.00", "96153.85", "-0.10", id="below-fixed"
            ),
            # M = F: exactly the plan's 3,000,000 is exempted, E = 400,000.
            pytest.param(
                "3000000.00", "2600000.00", "96153.85", "-0.10", id="equal-to-fixed"
            ),
            # M > F: the 500,000 excess stays in E = 900,000. A = 2,000,000:
            # 2,000,000 / 26 = 76,923.076... gives 76,923.08, and
            # 2,000,000 - 76,923.08 x 26 = -0.08.
            pytest.param(
                "3500000.00", "2100000.00", "76923.08", "-0.08", id="above-fixed"
            ),
        ],
    )
    def test_marked_fixed_expenses_are_exempted_up_to_the_plan(
        self, marked, remaining, daily_after, unallocated
    ):
        simulated, proposed = self._run(
            [
                _expense("2026-11-02T03:00:00+00:00", "400000.00"),
                {
                    **_expense("2026-11-03T03:00:00+00:00", marked),
                    "fixed_expense_plan_id": 42,
                },
            ]
        )

        assert simulated.remaining_balance == Decimal(remaining)
        assert proposed.daily_allowance_after == Decimal(daily_after)
        assert proposed.unallocated_amount == Decimal(unallocated)
        assert self._spread_r(proposed) == simulated.remaining_balance

    def test_overlapping_plans_deduct_an_expense_only_from_the_current_plan(self):
        """B19: an expense in the overlap is taken off the current plan once.

        Plan 41 opened on 2026-10-25 and still runs; plan 42 opened on
        2026-11-01, so plan 42 is current. Both read one ledger stand-in.
        """
        older = _plan(id=41, start_date=date(2026, 10, 25))
        repository = _OpenPlans([older, _plan()])
        database = UtcSessionPostgrest(
            [
                # 2026-10-27 in Vietnam: inside plan 41 only.
                _expense("2026-10-27T03:00:00+00:00", "700000.00"),
                # 2026-11-02 in Vietnam: inside both plans.
                _expense("2026-11-02T03:00:00+00:00", "400000.00"),
                # A fixed expense of plan 41 is ordinary spending of plan 42.
                {
                    **_expense("2026-11-03T03:00:00+00:00", "300000.00"),
                    "fixed_expense_plan_id": 41,
                },
            ],
            # Plan 41 has no allocation rows: asking for its id gives no R.
            allocated_plans=(42,),
        )
        source = _source(database.client(), lambda: self.CLOCK)

        simulated, proposed = self._both(source, repository)

        # E = 400,000 + 300,000, read once: R = 2,300,000 on both paths.
        assert simulated.remaining_balance == Decimal("2300000.00")
        assert self._spread_r(proposed) == Decimal("2300000.00")
        # Each path summed only plan 42's window, from 2026-11-01 in Vietnam.
        assert [read.get_list("transaction_date")[0] for read in database.reads] == [
            "gte.2026-10-31T17:00:00Z"
        ] * 2

        # Plan 41 is refused before its E is read, so no expense is taken twice.
        with pytest.raises(TransactionError) as simulated_older:
            PurchaseImpactService(
                repository, balance_source=source, today=lambda: self.TODAY
            ).simulate(
                PurchaseImpactRequest(plan_id=41, current_day=12, amount=self.PRICE)
            )
        with pytest.raises(TransactionError) as proposed_older:
            BudgetPlanService(
                repository, balance_source=source, today=lambda: self.TODAY
            ).propose(41, 12, self.PRICE)
        assert simulated_older.value.status == proposed_older.value.status == 409
        assert len(database.reads) == 2

    @pytest.mark.parametrize(
        "ledger", [True, False], ids=["no-allocations", "no-source"]
    )
    def test_an_unknown_e_is_insufficient_data_on_both_paths(self, ledger):
        class NoAllocations(UtcSessionPostgrest):
            def handle(self, request: httpx.Request) -> httpx.Response:
                if request.url.path.endswith("/daily_allocations"):
                    return httpx.Response(200, json=[])
                return super().handle(request)

        database = NoAllocations([_expense("2026-11-02T03:00:00+00:00", "400000.00")])
        source = _source(database.client()) if ledger else None
        repository = _OnePlanRepository(_plan())

        simulated = PurchaseImpactService(
            repository, balance_source=source, today=lambda: self.TODAY
        ).simulate(PurchaseImpactRequest(plan_id=42, current_day=5, amount=self.PRICE))
        with pytest.raises(InsufficientPlanData) as proposed:
            BudgetPlanService(
                repository, balance_source=source, today=lambda: self.TODAY
            ).propose(42, 5, self.PRICE)

        # No day-ratio R stands in: nothing is computed from a guess.
        assert simulated.level == "INSUFFICIENT_DATA"
        assert simulated.remaining_balance is None
        assert simulated.daily_capacity is None
        assert simulated.daily_allowance_after is None
        assert proposed.value.code == "INSUFFICIENT_DATA"
        assert proposed.value.status == 422
        # Without allocation rows the ledger is never summed.
        assert database.reads == []

    def test_a_negative_r_is_kept_and_currently_not_infeasible(self, monkeypatch):
        """Lock the answer of the older propose() path to R < 0.

        The simulation keeps R negative and says CRITICAL_DANGER. propose()
        hands the negative R to the engine, which refuses with a plain 422
        that carries no impact code. The propose_rebalance tool answers
        INFEASIBLE instead (ADR 0013); see TestOneEForSimulationAndProposal.
        """
        # E = 3,500,000 unmarked, so R = 3,000,000 - 3,500,000 = -500,000.
        database = UtcSessionPostgrest(
            [_expense("2026-11-02T03:00:00+00:00", "3500000.00")]
        )
        source = _source(database.client(), lambda: self.CLOCK)
        repository = _OnePlanRepository(_plan())
        # A clamped R of 0 is refused the same way, so record what the engine
        # is given.
        handed: list[Decimal] = []
        engine = application_layer.propose_rebalance

        def recording_engine(**inputs):
            handed.append(inputs["remaining_budget"])
            return engine(**inputs)

        monkeypatch.setattr(application_layer, "propose_rebalance", recording_engine)

        simulated = PurchaseImpactService(
            repository, balance_source=source, today=lambda: self.TODAY
        ).simulate(PurchaseImpactRequest(plan_id=42, current_day=5, amount=self.PRICE))
        with pytest.raises(TransactionError) as proposed:
            BudgetPlanService(
                repository, balance_source=source, today=lambda: self.TODAY
            ).propose(42, 5, self.PRICE)

        assert simulated.remaining_balance == Decimal("-500000.00")
        assert simulated.daily_capacity == Decimal("-23076.92")
        assert simulated.level == "CRITICAL_DANGER"
        assert handed == [Decimal("-500000.00")]
        assert proposed.value.status == 422
        assert getattr(proposed.value, "code", None) is None
        assert proposed.value.message == (
            "Purchase exceeds the remaining budget of the plan"
        )
        # Both paths summed the ledger once each.
        assert len(database.reads) == 2


class TestSavingsTargetChangedMidPlan:
    """A new plan version with another savings target keeps its spending.

    Version 1 saves 2,000,000 and grants 3,000,000. Version 2 lowers the
    target to 1,000,000 on day 5, so it grants 4,000,000. The same id keeps
    every expense recorded since day 1, read once against the new grant.
    """

    @staticmethod
    def _version_2() -> BudgetPlan:
        totals = compute_plan_totals(
            total_income=Decimal("8000000"),
            fixed_expenses=Decimal("3000000"),
            savings_target=Decimal("1000000"),
            duration_days=30,
            group_ratios=GroupRatios(),
        )
        return _plan(
            savings_target=Decimal("1000000"),
            spendable_budget=totals.spendable_budget,
            daily_allowance=totals.daily_allowance,
            groups=totals.groups,
            plan_version=2,
        )

    def _database(self) -> UtcSessionPostgrest:
        return UtcSessionPostgrest(
            [
                # Day 2 and day 4, before the change.
                _expense("2026-11-02T03:00:00+00:00", "500000.00"),
                _expense("2026-11-04T03:00:00+00:00", "300000.00"),
                # Day 6, after the change.
                _expense("2026-11-06T03:00:00+00:00", "200000.00"),
            ]
        )

    def test_the_new_grant_less_every_expense_once(self):
        database = self._database()

        remaining = _source(database.client()).remaining_balance(self._version_2(), 10)

        # 4,000,000 - (500,000 + 300,000 + 200,000), not 3,000,000 - 1,000,000
        # nor a carried 2,200,000 + 1,000,000 with the old expenses taken again.
        assert remaining == Decimal("3000000.00")
        assert len(database.reads) == 1

    def test_the_window_still_opens_at_the_plan_start(self):
        database = self._database()

        _source(database.client()).remaining_balance(self._version_2(), 10)

        assert database.reads[0].get_list("transaction_date")[0] == (
            "gte.2026-10-31T17:00:00Z"
        )

    def test_simulation_and_proposal_both_use_the_new_grant(self):
        plan = self._version_2()
        today = date(2026, 11, 10)
        source = _source(self._database().client())
        simulated = PurchaseImpactService(
            _OnePlanRepository(plan), balance_source=source, today=lambda: today
        ).simulate(
            PurchaseImpactRequest(plan_id=42, current_day=10, amount=Decimal("2000000"))
        )
        proposed = BudgetPlanService(
            _OnePlanRepository(plan), balance_source=source, today=lambda: today
        ).propose(42, 10, Decimal("2000000"))

        # R = 3,000,000 and A = 1,000,000 over n = 21 days.
        assert simulated.remaining_balance == Decimal("3000000.00")
        assert simulated.daily_capacity == Decimal("47619.05")
        assert proposed.daily_allowance_after == simulated.daily_capacity


class _ToolPlans(_OnePlanRepository):
    """The plan store the chat tools use, with the proposal's two calls."""

    def __init__(self, plan: BudgetPlan) -> None:
        super().__init__(plan)
        self.drafts: list = []

    def finance_revision(self) -> int:
        return 0

    def wallet(self, account_id: int) -> dict | None:
        owned = {"id": 7, "name": "Tiền mặt", "is_archived": False}
        return owned if account_id == 7 else None

    def wallets(self) -> list[dict]:
        return [{"id": 7, "name": "Tiền mặt"}]

    def create_proposal(self, draft):
        from uuid import UUID

        from app.domain.budget_plan import StoredProposal

        self.drafts.append(draft)
        return StoredProposal(
            id=UUID("00000000-0000-4000-8000-000000000042"),
            status="ACTIVE",
            expires_at=datetime(2026, 11, 5, 5, 10, tzinfo=UTC),
        )


class TestOneEForSimulationAndProposal:
    """Both chat tools read one E from one ledger, whatever created_at says.

    Day 5 at noon in Vietnam, n = 26, on the 3,000,000 plan. Two expenses
    dated inside the window carry a created_at after the preview moment:
    two minutes later, as a database clock ahead of the host's stamps it,
    and a year later. Two are outside E by definition whatever they were
    stamped: one dated after the preview, one the night before the plan.
    E = 1,000,000 + 500,000, so R = 1,500,000 on both paths.
    """

    CLOCK = datetime(2026, 11, 5, 12, 0, tzinfo=LOCAL_TIMEZONE)

    def _ledger(self) -> list[dict]:
        def late(**delta) -> str:
            return (self.CLOCK + timedelta(**delta)).isoformat()

        return [
            {
                **_expense("2026-11-02T03:00:00+00:00", "1000000.00"),
                "id": 1,
                "created_at": late(minutes=2),
            },
            {
                **_expense("2026-11-03T03:00:00+00:00", "500000.00"),
                "id": 2,
                "created_at": late(days=365),
            },
            # 12:30 on day 5 in Vietnam: after the preview, not yet spent.
            {
                **_expense("2026-11-05T05:30:00+00:00", "700000.00"),
                "id": 3,
                "created_at": late(minutes=2),
            },
            # 2026-10-31 23:30 in Vietnam: before the plan window opens.
            {
                **_expense("2026-10-31T16:30:00+00:00", "900000.00"),
                "id": 4,
                "created_at": late(minutes=2),
            },
        ]

    async def _both(self, monkeypatch, price: str, ledger: list[dict] | None = None):
        from unittest.mock import Mock

        import app.api.v1.chat_tools as chat_tools
        from app.domain.chat import ToolCall

        database = UtcSessionPostgrest(self._ledger() if ledger is None else ledger)
        repository = _ToolPlans(_plan())
        self.repository = repository
        monkeypatch.setattr(
            chat_tools, "SupabaseBudgetPlanRepository", lambda *a, **k: repository
        )
        monkeypatch.setattr(
            chat_tools, "current_moment", lambda: self.CLOCK, raising=False
        )
        tools = chat_tools.build_tool_registry(
            client=database.client(), user_id="owner", places=Mock()
        )
        arguments = {"plan_id": 42, "item_name": "Tai nghe", "price": price}
        simulated = await tools.run(
            ToolCall(
                name="simulate_purchase_impact",
                arguments={**arguments, "current_day": 5},
            )
        )
        proposed = await tools.run(
            ToolCall(name="propose_rebalance", arguments={**arguments, "account_id": 7})
        )
        assert simulated.ok, simulated.error
        assert proposed.ok, proposed.error
        return simulated.data, proposed.data

    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        ("price", "infeasible"),
        [("1499999.99", False), ("1500000.00", False), ("1500000.01", True)],
    )
    async def test_both_tools_read_the_same_r_and_agree_on_infeasible(
        self, monkeypatch, price, infeasible
    ):
        simulated, proposed = await self._both(monkeypatch, price)

        assert simulated["remaining_balance"] == proposed["remaining_balance"]
        assert simulated["risk_level"] == proposed["risk_level"]
        assert simulated["daily_capacity"] == proposed["daily_capacity"]
        assert Decimal(proposed["remaining_balance"]) == Decimal("1500000.00")
        simulated_short = Decimal(simulated["remaining_balance"]) < Decimal(price)
        assert simulated_short == (proposed["level"] == "INFEASIBLE") == infeasible

    @pytest.mark.asyncio
    async def test_a_negative_r_is_critical_to_simulate_and_infeasible_to_propose(
        self, monkeypatch
    ):
        # E = 3,500,000 inside the window: R = 3,000,000 - 3,500,000 = -500,000.
        ledger = [_expense("2026-11-02T03:00:00+00:00", "3500000.00")]

        simulated, proposed = await self._both(monkeypatch, "100000", ledger)

        assert simulated["level"] == "CRITICAL_DANGER"
        assert simulated["remaining_balance"] == "-500000.00"
        assert proposed["level"] == "INFEASIBLE"
        assert proposed["remaining_balance"] == "-500000.00"
        assert proposed["infeasible_reason"] == (
            "Khoản mua vượt số tiền còn lại của kế hoạch."
        )
        assert proposed["chips"] == []
        assert proposed["proposal_id"] is None
        assert self.repository.drafts == []


class TestAMissingRevisionTableIsAReadable503:
    """A database still without 202611290001 has no finance_revisions.

    Both chat tools read the revision first, so the user is told that the
    feature is not ready rather than a raw error or a generic failure.
    """

    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        ("tool", "arguments"),
        [
            (
                "simulate_purchase_impact",
                {"plan_id": 42, "current_day": 5, "item_name": "Tai", "price": "1"},
            ),
            ("propose_rebalance", {"plan_id": 42, "item_name": "Tai", "price": "1"}),
        ],
    )
    async def test_both_tools_report_the_missing_table(self, tool, arguments):
        from unittest.mock import Mock

        from app.api.v1.chat_tools import build_tool_registry
        from app.domain.chat import ToolCall
        from app.infrastructure.repositories.budget_plans import (
            FINANCE_REVISION_UNAVAILABLE,
        )

        def handle(request: httpx.Request) -> httpx.Response:
            assert request.url.path.endswith("/finance_revisions"), request.url
            return httpx.Response(
                404,
                json={
                    "code": "PGRST205",
                    "message": "Could not find the table 'public.finance_revisions'",
                    "details": None,
                    "hint": None,
                },
            )

        tools = build_tool_registry(
            client=_mock_client(handle), user_id="owner", places=Mock()
        )

        outcome = await tools.run(ToolCall(name=tool, arguments=arguments))

        assert not outcome.ok
        assert outcome.error == FINANCE_REVISION_UNAVAILABLE
