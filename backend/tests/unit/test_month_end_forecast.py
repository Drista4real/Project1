"""Tests for the month-end forecast formula, its inputs and API (ADR 0022)."""

from collections.abc import Callable
from datetime import date
from decimal import Decimal

import httpx
import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError
from supabase import ClientOptions, create_client

from app.api.v1.endpoints.month_end_forecast import get_month_end_forecast_service
from app.application.month_end_forecast import MonthEndForecastService
from app.domain.month_end_forecast import (
    MonthEndForecastInputs,
    average_daily_spending,
    forecast_month_end,
)
from app.domain.recurring_items import (
    LedgerEntry,
    RecurringItem,
    due_dates,
    expected_income,
    settle_month,
    unpaid_expenses,
)
from app.infrastructure.repositories.month_end_forecast import (
    SupabaseMonthEndForecastSource,
)
from app.main import app

TODAY = date(2027, 1, 17)


def _inputs(**overrides) -> MonthEndForecastInputs:
    """The worked example of KZ-30."""
    values = {
        "total_balance": Decimal("5000000"),
        "expected_income": Decimal("0"),
        "unpaid_fixed_expenses": Decimal("1500000"),
        "average_daily_flexible_spending": Decimal("150000"),
        "savings_target": Decimal("500000"),
        "days_left": 15,
        "days_with_data": 30,
    }
    return MonthEndForecastInputs(**(values | overrides))


class TestFormula:
    def test_the_worked_example(self):
        result = forecast_month_end(_inputs())
        assert result.month_end_balance == Decimal("1250000")
        assert result.daily_spendable == Decimal("200000")
        assert not result.is_estimate
        assert not result.is_negative

    def test_expected_income_raises_both_figures(self):
        result = forecast_month_end(_inputs(expected_income=Decimal("1500000")))
        assert result.month_end_balance == Decimal("2750000")
        assert result.daily_spendable == Decimal("300000")

    def test_the_last_day_still_has_one_day(self):
        result = forecast_month_end(_inputs(days_left=1))
        assert result.month_end_balance == Decimal("3350000")
        assert result.daily_spendable == Decimal("3000000")

    def test_zero_days_left_is_refused(self):
        with pytest.raises(ValidationError):
            _inputs(days_left=0)

    def test_no_data_is_an_estimate_without_flexible_spending(self):
        average = average_daily_spending(Decimal("0"), 0)
        result = forecast_month_end(
            _inputs(average_daily_flexible_spending=average, days_with_data=0)
        )
        assert result.is_estimate
        assert result.month_end_balance == Decimal("3500000")

    @pytest.mark.parametrize(("days", "estimate"), [(13, True), (14, False)])
    def test_fourteen_days_of_data_end_the_estimate(self, days, estimate):
        assert forecast_month_end(_inputs(days_with_data=days)).is_estimate is estimate

    def test_a_negative_forecast_warns(self):
        result = forecast_month_end(_inputs(total_balance=Decimal("3000000")))
        assert result.month_end_balance == Decimal("-750000")
        assert result.is_negative
        assert result.daily_spendable == Decimal("66666.66")

    def test_exactly_zero_is_not_negative(self):
        result = forecast_month_end(_inputs(total_balance=Decimal("3750000")))
        assert result.month_end_balance == 0
        assert not result.is_negative

    def test_nothing_to_spend_gives_zero_a_day(self):
        result = forecast_month_end(_inputs(total_balance=Decimal("1000000")))
        assert result.daily_spendable == 0


def _item(**overrides) -> RecurringItem:
    values = {
        "id": 1,
        "description": "Tiền trọ",
        "amount": Decimal("1500000"),
        "category_id": 7,
        "frequency": "monthly",
        "start_date": date(2026, 1, 5),
        "next_date": date(2027, 1, 5),
    }
    return RecurringItem(**(values | overrides))


def _entry(**overrides) -> LedgerEntry:
    values = {"id": 1, "amount": Decimal("1500000"), "day": date(2027, 1, 5)}
    return LedgerEntry(**(values | overrides))


class TestDueDates:
    @pytest.mark.parametrize(
        ("frequency", "next_date", "expected"),
        [
            ("weekly", date(2026, 12, 30), [6, 13, 20, 27]),
            ("biweekly", date(2027, 2, 3), [6, 20]),
            ("monthly", date(2026, 8, 31), [31]),
            ("quarterly", date(2026, 10, 9), [9]),
            ("quarterly", date(2026, 11, 9), []),
            ("yearly", date(2028, 1, 9), [9]),
            ("yearly", date(2026, 2, 9), []),
        ],
    )
    def test_the_schedule_repeats_in_both_directions(
        self, frequency, next_date, expected
    ):
        item = _item(frequency=frequency, next_date=next_date)
        assert [day.day for day in due_dates(item, TODAY)] == expected

    def test_a_daily_item_is_due_every_day(self):
        assert len(due_dates(_item(frequency="daily"), TODAY)) == 31

    def test_a_day_the_month_lacks_falls_on_its_last_day(self):
        item = _item(next_date=date(2027, 1, 31))
        assert due_dates(item, date(2027, 2, 1)) == [date(2027, 2, 28)]

    def test_nothing_is_due_after_the_end_date(self):
        assert due_dates(_item(end_date=date(2027, 1, 4)), TODAY) == []


class TestSettlement:
    def _unpaid(self, item: RecurringItem, *entries: LedgerEntry) -> Decimal:
        return unpaid_expenses([item], settle_month([item], entries, TODAY), TODAY)

    @pytest.mark.parametrize(
        "paid",
        [
            {"category_id": 7},
            {"marked_fixed": True},
            {"notes": ("NGUYEN VAN A chuyen tien tro T1",)},
            {"notes": ("tiền  TRỌ",), "amount": Decimal("1550000")},
        ],
    )
    def test_a_matching_entry_pays_the_item(self, paid):
        assert self._unpaid(_item(), _entry(**paid)) == 0

    @pytest.mark.parametrize(
        "other",
        [
            {},
            {"category_id": 7, "amount": Decimal("50000")},
            {"notes": ("ăn phở gần tiền trọ",), "amount": Decimal("50000")},
            {"notes": ("tiền trọng",)},
            {"category_id": 7, "day": date(2026, 12, 31)},
        ],
    )
    def test_any_other_entry_leaves_it_owed(self, other):
        assert self._unpaid(_item(), _entry(**other)) == Decimal("1500000")

    def test_an_uncategorized_item_never_matches_by_missing_category(self):
        assert self._unpaid(_item(category_id=None), _entry()) == Decimal("1500000")

    def test_one_entry_pays_only_one_item(self):
        items = [_item(), _item(id=2)]
        settlement = settle_month(items, [_entry(category_id=7)], TODAY)
        assert settlement.settled == {1: 1, 2: 0}

    def test_the_exact_amount_wins_over_the_name_alone(self):
        items = [_item(amount=Decimal("1")), _item(id=2)]
        entry = _entry(notes=("Tiền trọ",))
        assert settle_month(items, [entry], TODAY).settled == {1: 0, 2: 1}

    def test_a_second_payment_is_not_part_of_the_item(self):
        entries = [_entry(category_id=7), _entry(id=2, category_id=7)]
        assert settle_month([_item()], entries, TODAY).entry_ids == {1}

    def test_an_item_the_user_moved_to_next_month_is_not_owed(self):
        assert self._unpaid(_item(next_date=date(2027, 2, 5))) == 0

    def test_only_the_latest_overdue_date_counts(self):
        # Overdue since the 1st: one of 16 days, plus 15 days from today on.
        item = _item(frequency="daily", next_date=date(2027, 1, 1))
        assert self._unpaid(item) == 16 * item.amount

    def test_income_counts_from_today_until_received(self):
        def coming(next_date: date, *entries: LedgerEntry) -> Decimal:
            item = _item(next_date=next_date)
            settlement = settle_month([item], entries, TODAY)
            return expected_income([item], settlement, TODAY)

        assert coming(date(2027, 1, 16)) == 0
        assert coming(TODAY) == Decimal("1500000")
        assert coming(date(2027, 1, 25)) == Decimal("1500000")
        assert coming(date(2027, 1, 25), _entry(category_id=7)) == 0

    def test_payments_settle_only_the_dates_since_the_item_started(self):
        start = date(2027, 1, 20)
        item = _item(frequency="weekly", start_date=start, next_date=start)
        paid = [
            _entry(id=day, day=date(2027, 1, day), category_id=7) for day in (20, 27)
        ]
        settlement = settle_month([item], paid, start)
        assert unpaid_expenses([item], settlement, date(2027, 1, 28)) == 0
        settlement = settle_month([item], paid[:1], start)
        assert unpaid_expenses([item], settlement, start) == item.amount
        assert expected_income([item], settlement, start) == item.amount

    def test_an_entry_before_the_start_does_not_pay_a_later_date(self):
        # The entry is still that fixed expense, so it is not flexible spending.
        item = _item(start_date=TODAY, next_date=TODAY)
        settlement = settle_month([item], [_entry(category_id=7)], TODAY)
        assert settlement.entry_ids == {1}
        assert unpaid_expenses([item], settlement, TODAY) == item.amount

    def test_earlier_entries_leave_room_for_those_since_the_start(self):
        start = date(2027, 1, 20)
        item = _item(frequency="weekly", start_date=start, next_date=start)
        entries = [
            _entry(id=day, day=date(2027, 1, day), category_id=7)
            for day in (2, 3, 4, 5, 6, 20, 27)
        ]
        settlement = settle_month([item], entries, start)
        assert settlement.settled == {1: 2}
        assert settlement.entry_ids == {2, 3, 20, 27}

    def test_a_salary_of_another_amount_is_received_by_its_category(self):
        item = _item(
            description="Lương", amount=Decimal("10000000"), next_date=TODAY
        )
        salary = _entry(
            day=TODAY,
            amount=Decimal("10200000"),
            category_id=7,
            notes=("CTY ABC TT LUONG T1",),
        )
        received = settle_month([item], [salary], TODAY, by_category=True)
        assert expected_income([item], received, TODAY) == 0
        # An expense needs more than its category to hide a bill.
        assert settle_month([item], [salary], TODAY).settled == {1: 0}

    @pytest.mark.parametrize(
        ("amount", "still_expected"),
        [("50000", True), ("4999999", True), ("5000000", False)],
    )
    def test_a_small_bonus_is_not_the_salary(self, amount, still_expected):
        salary = _item(amount=Decimal("10000000"), next_date=date(2027, 1, 25))
        bonus = _entry(day=date(2027, 1, 3), amount=Decimal(amount), category_id=7)
        received = settle_month([salary], [bonus], TODAY, by_category=True)
        expected = salary.amount if still_expected else 0
        assert expected_income([salary], received, TODAY) == expected

    def test_a_salary_settles_the_larger_of_two_items_in_its_category(self):
        bonus = _item(id=1, amount=Decimal("2000000"), next_date=TODAY)
        salary = _item(id=2, amount=Decimal("10000000"), next_date=TODAY)
        entry = _entry(day=TODAY, amount=Decimal("10200000"), category_id=7)
        received = settle_month([bonus, salary], [entry], TODAY, by_category=True)
        assert received.settled == {1: 0, 2: 1}


class _Source:
    """In-memory reads; ``entries`` applies the day range as the adapter does."""

    def __init__(self, bills=(), incomes=(), spending=(), received=(), first=None):
        self.items = {"expense": list(bills), "income": list(incomes)}
        self.ledger = {"expense": list(spending), "income": list(received)}
        self.first = first

    def total_balance(self) -> Decimal:
        return Decimal("5000000")

    def savings_target(self) -> Decimal:
        return Decimal("500000")

    def first_entry_day(self) -> date | None:
        return self.first

    def recurring_items(self, kind: str) -> list[RecurringItem]:
        return self.items[kind]

    def entries(self, kind: str, start: date, end: date) -> list[LedgerEntry]:
        return [entry for entry in self.ledger[kind] if start <= entry.day <= end]


class TestService:
    def test_fixed_expenses_stay_out_of_flexible_spending_without_a_plan(self):
        source = _Source(
            bills=[_item()],
            spending=[
                # Last month's rent is matched although the plan marker is absent.
                _entry(id=1, day=date(2026, 12, 20), category_id=7),
                _entry(
                    id=2,
                    day=date(2026, 12, 21),
                    amount=Decimal("900000"),
                    marked_fixed=True,
                ),
                _entry(id=3, day=date(2026, 12, 22), amount=Decimal("300000")),
            ],
            first=date(2026, 1, 1),
        )
        inputs = MonthEndForecastService(source).load(TODAY).inputs
        assert inputs.average_daily_flexible_spending == Decimal("10000.00")
        assert inputs.unpaid_fixed_expenses == Decimal("1500000")
        assert inputs.days_with_data == 30
        assert inputs.days_left == 15

    def test_the_window_is_the_thirty_full_days_before_today(self):
        days = [date(2026, 12, 17), date(2026, 12, 18), date(2027, 1, 16), TODAY]
        source = _Source(
            spending=[
                _entry(id=index, day=day, amount=Decimal(300 * 10**index))
                for index, day in enumerate(days)
            ],
            first=date(2026, 12, 17),
        )
        inputs = MonthEndForecastService(source).load(TODAY).inputs
        # The 17th is 31 days back and today is not over, so 3,000 + 30,000.
        assert inputs.average_daily_flexible_spending == Decimal("1100.00")

    def test_a_short_history_is_divided_by_its_own_days(self):
        source = _Source(
            spending=[_entry(day=date(2027, 1, 12), amount=Decimal("500000"))],
            first=date(2027, 1, 12),
        )
        result = MonthEndForecastService(source).load(TODAY)
        assert result.inputs.days_with_data == 5
        assert result.inputs.average_daily_flexible_spending == Decimal("100000.00")
        assert result.is_estimate

    @pytest.mark.parametrize("first", [None, TODAY, date(2027, 1, 20)])
    def test_no_full_day_of_data_yet(self, first):
        result = MonthEndForecastService(_Source(first=first)).load(TODAY)
        assert result.inputs.days_with_data == 0
        assert result.month_end_balance == Decimal("5000000")
        assert result.is_estimate

    def test_the_last_day_of_the_month(self):
        result = MonthEndForecastService(_Source()).load(date(2027, 1, 31))
        assert result.inputs.days_left == 1
        assert result.daily_spendable == Decimal("4500000")

    def test_a_received_salary_is_not_expected_again(self):
        source = _Source(
            incomes=[_item(next_date=TODAY)],
            received=[_entry(day=TODAY, amount=Decimal("1700000"), category_id=7)],
        )
        result = MonthEndForecastService(source).load(TODAY)
        assert result.inputs.expected_income == 0

    def test_expected_income_of_this_month_is_added(self):
        source = _Source(incomes=[_item(next_date=date(2027, 1, 25))])
        result = MonthEndForecastService(source).load(TODAY)
        assert result.inputs.expected_income == Decimal("1500000")


def _client(handle: Callable[[httpx.Request], httpx.Response]):
    return create_client(
        "https://example.supabase.co",
        "sb_publishable_example",
        options=ClientOptions(
            httpx_client=httpx.Client(transport=httpx.MockTransport(handle))
        ),
    )


class TestSupabaseSource:
    def _source(self, rows: list[dict]):
        self.requests: list[httpx.Request] = []

        def handle(request: httpx.Request) -> httpx.Response:
            self.requests.append(request)
            count = {"content-range": f"0-{len(rows) - 1}/{len(rows)}"}
            return httpx.Response(200, json=rows, headers=count)

        return SupabaseMonthEndForecastSource(_client(handle), "owner")

    def test_entries_are_read_for_vietnam_days(self):
        source = self._source(
            [
                {
                    "id": 3,
                    "amount": 50000.5,
                    "category_id": None,
                    "clean_description": "Ăn phở",
                    "raw_description": None,
                    "fixed_expense_plan_id": 42,
                    "transaction_date": "2026-12-31T17:30:00+00:00",
                }
            ]
        )
        entries = source.entries("expense", date(2027, 1, 1), date(2027, 1, 31))
        assert entries == [
            LedgerEntry(
                id=3,
                amount=Decimal("50000.5"),
                day=date(2027, 1, 1),
                notes=("Ăn phở",),
                marked_fixed=True,
            )
        ]
        params = self.requests[0].url.params
        assert params["user_id"] == "eq.owner"
        # A transfer is its own transaction type, so it is never read here.
        assert params["transaction_type"] == "eq.expense"
        assert params.get_list("transaction_date") == [
            "gte.2026-12-31T17:00:00Z",
            "lt.2027-01-31T17:00:00Z",
        ]

    def test_recurring_items_are_the_active_ones_of_the_owner(self):
        row = {
            "id": 1,
            "description": "Tiền trọ",
            "amount": 1500000.0,
            "category_id": 7,
            "frequency": "monthly",
            "start_date": "2026-01-05",
            "next_execution_date": "2027-01-05",
            "end_date": None,
        }
        source = self._source([row, row | {"id": 2, "end_date": "2027-06-30"}])
        assert source.recurring_items("expense") == [
            _item(),
            _item(id=2, end_date=date(2027, 6, 30)),
        ]
        params = self.requests[0].url.params
        assert params["user_id"] == "eq.owner"
        assert params["is_active"] == "eq.true"

    def test_the_first_entry_day(self):
        moment = {"transaction_date": "2026-12-31T17:00:00+00:00"}
        assert self._source([moment]).first_entry_day() == date(2027, 1, 1)
        assert self._source([]).first_entry_day() is None

    def test_the_balance_is_the_sum_of_the_wallets(self):
        source = self._source([{"balance": 4500000}, {"balance": "500000.00"}])
        assert source.total_balance() == Decimal("5000000")

    def test_a_missing_savings_target_is_zero(self):
        source = self._source([{"payroll_day": 5, "monthly_savings_target": None}])
        assert source.savings_target() == 0


class TestEndpoint:
    def test_the_forecast_and_its_inputs_are_returned(self):
        app.dependency_overrides[get_month_end_forecast_service] = lambda: (
            MonthEndForecastService(_Source())
        )
        try:
            with TestClient(app) as client:
                response = client.get("/api/v1/month-end-forecast")
        finally:
            app.dependency_overrides.clear()
        assert response.status_code == 200
        body = response.json()
        assert body["month_end_balance"] == "5000000.00"
        assert body["inputs"]["expected_income"] == "0.00"
        assert body["is_estimate"] is True
        assert body["is_negative"] is False
        assert set(body["inputs"]) == set(MonthEndForecastInputs.model_fields)

    def test_it_needs_a_signed_in_user(self, client):
        assert client.get("/api/v1/month-end-forecast").status_code == 401
