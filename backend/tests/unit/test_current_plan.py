"""The current plan rule and the expiry of a plan past its last day.

A plan is valid through its last day, ``start_date + duration_days - 1``, in
Vietnam time. Among the owner's started, unexpired ``ACTIVE`` or
``REBALANCED`` plans exactly one is current: the latest ``start_date``, and
the larger id on a tie.
"""

from datetime import UTC, date, datetime
from decimal import Decimal

import pytest

from app.domain.budget_plan import (
    BudgetPlan,
    is_plan_expired,
    local_date,
    plan_end_date,
    select_current_plan,
)

START = date(2026, 11, 1)


def _plan(plan_id: int = 1, **overrides) -> BudgetPlan:
    payload = {
        "id": plan_id,
        "title": "Kế hoạch",
        "status": "ACTIVE",
        "total_income": Decimal("8000000"),
        "duration_days": 7,
        "savings_target": Decimal("1000000"),
        "fixed_expenses": Decimal("1400000"),
        "start_date": START,
        "spendable_budget": Decimal("5600000"),
        "daily_allowance": Decimal("800000"),
        "survival_floor": Decimal("200000"),
        "plan_version": 1,
        "config_version": "budget-engine-v1",
        "groups": (),
    }
    payload.update(overrides)
    return BudgetPlan(**payload)


class TestPlanExpiry:
    """A plan is valid on its last day and expired the day after."""

    def test_the_last_day_is_start_plus_duration_minus_one(self):
        assert plan_end_date(START, 7) == date(2026, 11, 7)

    def test_a_one_day_plan_ends_on_its_start_day(self):
        assert plan_end_date(START, 1) == START

    def test_the_plan_is_still_valid_on_its_last_day(self):
        assert not is_plan_expired(_plan(), date(2026, 11, 7))

    def test_the_plan_expires_the_day_after_its_last_day(self):
        assert is_plan_expired(_plan(), date(2026, 11, 8))

    def test_a_plan_that_has_not_started_is_not_expired(self):
        assert not is_plan_expired(_plan(), date(2026, 10, 25))


class TestVietnamDay:
    """The plan day turns at midnight in Ho Chi Minh, not in UTC."""

    def test_23_59_in_vietnam_is_still_the_last_day(self):
        moment = datetime(2026, 11, 7, 16, 59, tzinfo=UTC)  # 23:59 +07:00
        assert local_date(moment) == date(2026, 11, 7)
        assert not is_plan_expired(_plan(), local_date(moment))

    def test_00_00_in_vietnam_is_the_next_day(self):
        moment = datetime(2026, 11, 7, 17, 0, tzinfo=UTC)  # 00:00 +07:00
        assert local_date(moment) == date(2026, 11, 8)
        assert is_plan_expired(_plan(), local_date(moment))

    def test_a_naive_moment_is_rejected(self):
        with pytest.raises(ValueError):
            local_date(datetime(2026, 11, 7, 12, 0))


class TestSelectCurrentPlan:
    """Exactly one plan is current, or none."""

    TODAY = date(2026, 11, 5)

    def test_no_plan_means_no_current_plan(self):
        assert select_current_plan([], self.TODAY) is None

    def test_overlapping_plans_pick_the_latest_start_date(self):
        older = _plan(9, start_date=date(2026, 11, 1))
        newer = _plan(3, start_date=date(2026, 11, 3))
        assert select_current_plan([older, newer], self.TODAY) == newer

    def test_a_tie_on_start_date_picks_the_larger_id(self):
        low = _plan(4)
        high = _plan(7)
        assert select_current_plan([high, low], self.TODAY) == high
        assert select_current_plan([low, high], self.TODAY) == high

    def test_a_plan_that_has_not_started_is_not_current(self):
        started = _plan(1)
        future = _plan(2, start_date=date(2026, 11, 6))
        assert select_current_plan([started, future], self.TODAY) == started

    def test_a_future_plan_alone_means_there_is_no_current_plan(self):
        future = _plan(2, start_date=date(2026, 11, 6))

        assert select_current_plan([future], self.TODAY) is None

    def test_a_plan_starting_today_is_current(self):
        today = _plan(2, start_date=self.TODAY)
        assert select_current_plan([_plan(1), today], self.TODAY) == today

    def test_an_expired_plan_is_not_current(self):
        expired = _plan(1, start_date=date(2026, 10, 1))
        assert select_current_plan([expired], self.TODAY) is None

    def test_a_plan_is_current_on_its_last_valid_day(self):
        plan = _plan()

        assert select_current_plan([plan], date(2026, 11, 7)) == plan

    def test_a_plan_is_not_current_the_day_after_its_last_valid_day(self):
        plan = _plan()

        assert select_current_plan([plan], date(2026, 11, 8)) is None

    def test_a_rebalanced_plan_can_be_current(self):
        plan = _plan(1, status="REBALANCED")
        assert select_current_plan([plan], self.TODAY) == plan

    @pytest.mark.parametrize(
        "status", ["COLLECTING", "READY", "CANCELLED", "EXPIRED"]
    )
    def test_other_statuses_are_never_current(self, status):
        assert select_current_plan([_plan(1, status=status)], self.TODAY) is None
