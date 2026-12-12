"""The goal plan engine (ADR 0018).

The shared cases in ``tests/fixtures/goal_plan_cases.json`` hold expected
outputs computed independently of the engine, with exact ``Fraction``
arithmetic from the ADR's rules (the file's ``note`` says how);
``tests/backend-e2e/sql/goal_plan_allocation_test.sql`` checks the database
function against the same file, so the engine and the database agree.
"""

import json
import random
from datetime import date, timedelta
from decimal import Decimal
from pathlib import Path

import pytest
from pydantic import ValidationError

from app.domain.budget_plan import (
    BudgetPlan,
    EnvelopeCapacity,
    PlanGroup,
    PlanTotals,
    evaluate_purchase_impact,
    propose_rebalance,
)
from app.domain.envelope_floors import daily_group_floors, daily_pillar_floors
from app.domain.goal_plan import (
    REASON_MESSAGES,
    GoalPlanInputs,
    GoalPlanReview,
    review_goal_plan,
)

CASES = json.loads(
    (Path(__file__).parents[1] / "fixtures" / "goal_plan_cases.json").read_text(
        encoding="utf-8"
    )
)["cases"]
_BY_NAME = {case["name"]: case for case in CASES}


def _review(name: str, **changes) -> GoalPlanReview:
    inputs = {**_BY_NAME[name]["inputs"], **changes}
    return review_goal_plan(GoalPlanInputs.model_validate(inputs))


class TestTheSharedCases:
    @pytest.mark.parametrize("case", CASES, ids=[case["name"] for case in CASES])
    def test_the_engine_gives_the_independently_computed_output(self, case):
        review = review_goal_plan(GoalPlanInputs.model_validate(case["inputs"]))

        assert review.model_dump(mode="json") == case["expected"]

    def test_the_cases_reach_every_level_and_reason(self):
        outcomes = {
            case["expected"]["level"] or case["expected"]["not_applicable_reason"]
            for case in CASES
        } | {case["expected"]["infeasible_reason"] for case in CASES}

        assert outcomes >= {
            "FITS", "CUT_WANTS", "CUT_NEEDS", "BELOW_FLOOR", "INFEASIBLE",
            "NO_DAYS_LEFT", "DEADLINE_NOT_AFTER_TODAY", "GOAL_REACHED",
            "NO_SPENDABLE_MONEY", "BELOW_CATEGORY_LIMITS", "TOO_SMALL_TO_SPLIT",
        }  # fmt: skip


class TestTheAdrExample:
    """ADR 0018's example, worked by hand here rather than read from a file."""

    def test_the_savings_target_and_the_money_of_the_plan(self):
        review = _review("adr_example")

        # D = 2027-03-31 − 2026-12-11 + 1, n = 2026-12-31 − 2026-12-11 + 1.
        assert (review.days_to_target, review.duration_days) == (111, 21)
        # 10,000,000 × 21 / 111 = 1,891,891.8918…, rounded up to the cent.
        assert review.savings_target == Decimal("1891891.90")
        # 6,000,000 − max(0, 300,000 − 120,000).
        assert review.carry == Decimal("5820000.00")
        # 3,000,000 − 2,000,000 marked.
        assert review.fixed_new == Decimal("1000000.00")
        assert review.total_income == Decimal("6820000.00")
        assert review.spendable_budget == Decimal("3928108.10")
        assert review.start_date == date(2026, 12, 11)


class TestTheLevels:
    def test_fits_puts_the_whole_surplus_on_lifestyle(self):
        review = _review("fits")
        totals = {group.group_key: group.total_amount for group in review.groups}

        assert review.level == "FITS"
        assert totals["food"] == Decimal("180000.00") * 21
        assert totals["transport"] == Decimal("45000.00") * 21
        assert totals["lifestyle"] == (
            review.spendable_budget - totals["food"] - totals["transport"]
        )

    def test_cut_wants_leaves_food_and_transport_untouched(self):
        review = _review("cut_wants")
        totals = {group.group_key: group.total_amount for group in review.groups}

        assert review.level == "CUT_WANTS"
        assert totals["food"] == Decimal("180000.00") * 21
        assert totals["transport"] == Decimal("45000.00") * 21
        assert totals["lifestyle"] < Decimal("75000.00") * 21

    def test_cut_needs_keeps_lifestyle_at_its_floor(self):
        review = _review("cut_needs_with_floors")
        limit = EnvelopeCapacity(pillar="wants", category_limit_total=Decimal("500000"))
        floor = daily_pillar_floors({"wants": limit}, 21)["wants"]

        assert review.level == "CUT_NEEDS"
        assert review.groups[2].total_amount == floor * 21

    def test_the_floor_flag_outranks_the_cut_and_equal_is_not_below(self):
        assert _review("below_floor").level == "BELOW_FLOOR"
        assert _review("below_floor").cut_level == "FITS"
        assert _review("floor_equal_is_not_below").below_floor is False
        assert _review("floor_a_cent_above_is_below").below_floor is True
        # Above fixed_new, but under the stored floor 1.01 x 21 = 21.21.
        assert _review("floor_rounded_up_is_below").below_floor is True

    @pytest.mark.parametrize(
        ("name", "reason"),
        [
            ("no_days_left", "NO_DAYS_LEFT"),
            ("deadline_today", "DEADLINE_NOT_AFTER_TODAY"),
            ("goal_reached", "GOAL_REACHED"),
            ("goal_reached_by_saved_amount", "GOAL_REACHED"),
        ],
    )
    def test_a_goal_that_cannot_be_planned_has_a_reason_and_no_money(
        self, name, reason
    ):
        review = _review(name)

        assert review.not_applicable_reason == reason
        assert review.level is None
        assert review.infeasible_reason is None
        assert review.savings_target is None and review.groups == ()
        assert reason in REASON_MESSAGES

    @pytest.mark.parametrize(
        ("name", "reason"),
        [
            ("negative_carry", "NO_SPENDABLE_MONEY"),
            ("spendable_zero", "NO_SPENDABLE_MONEY"),
            ("below_category_limits", "BELOW_CATEGORY_LIMITS"),
            ("too_small_to_split", "TOO_SMALL_TO_SPLIT"),
        ],
    )
    def test_infeasible_keeps_the_figures_but_offers_no_plan(self, name, reason):
        review = _review(name)

        assert review.level == "INFEASIBLE"
        assert review.infeasible_reason == reason
        assert review.spendable_budget is not None
        assert review.groups == () and review.cut_level is None
        assert reason in REASON_MESSAGES

    def test_a_negative_carry_is_kept(self):
        assert _review("negative_carry").carry == Decimal("-680000.00")

    def test_spending_above_today_s_allocation_reserves_nothing(self):
        assert _review("overspent_today").carry == Decimal("6000000.00")


class TestTheInputs:
    def test_today_s_allocation_needs_every_plan_group(self):
        inputs = dict(_BY_NAME["adr_example"]["inputs"])
        inputs["today_allocation"] = {"food": "1.00", "transport": "1.00"}

        with pytest.raises(ValidationError):
            GoalPlanInputs.model_validate(inputs)

    @pytest.mark.parametrize("amount", ["0.001", "-1.00"])
    def test_an_allocation_amount_is_cents_and_not_negative(self, amount):
        inputs = dict(_BY_NAME["adr_example"]["inputs"])
        inputs["today_allocation"] = {**inputs["today_allocation"], "food": amount}

        with pytest.raises(ValidationError):
            GoalPlanInputs.model_validate(inputs)


def _random_inputs(rng: random.Random) -> GoalPlanInputs:
    def cents(low: int, high: int) -> str:
        return str(Decimal(rng.randint(low * 100, high * 100)) / 100)

    today = date(2026, 12, 10)
    limits = {
        pillar: cents(0, 6_000_000)
        for pillar in ("needs", "wants")
        if rng.random() < 0.6
    }
    last_day = today + timedelta(days=rng.randint(0, 40))
    return GoalPlanInputs.model_validate(
        {
            "today": today.isoformat(),
            "current_plan_last_day": last_day.isoformat(),
            "remaining_balance": cents(-1_000_000, 30_000_000),
            "today_allocation": {
                # A funded pillar with nothing today must still get its floor.
                "food": cents(0, 400_000) if rng.random() < 0.9 else "0.00",
                "transport": cents(0, 100_000) if rng.random() < 0.8 else "0.00",
                "lifestyle": cents(0, 200_000) if rng.random() < 0.85 else "0.00",
            },
            "today_spent": cents(0, 500_000),
            "fixed_expenses": cents(0, 10_000_000),
            "marked_fixed": cents(0, 10_000_000),
            "target_amount": cents(1, 50_000_000),
            "current_amount": cents(0, 20_000_000),
            "target_date": (today + timedelta(days=rng.randint(-2, 400))).isoformat(),
            "category_limits": limits,
        }
    )


_RANDOM = [_random_inputs(random.Random(seed)) for seed in range(400)]


def _capacity(inputs: GoalPlanInputs) -> dict[str, EnvelopeCapacity]:
    return {
        pillar: EnvelopeCapacity(pillar=pillar, category_limit_total=limit)
        for pillar, limit in inputs.category_limits.items()
    }


class TestInvariants:
    """Over 400 seeded random inputs; a failing seed is reproducible."""

    @pytest.mark.parametrize("seed", range(len(_RANDOM)))
    def test_a_feasible_plan_holds_every_rule(self, seed):
        inputs = _RANDOM[seed]
        review = review_goal_plan(inputs)

        # The same inputs, the same plan.
        assert review_goal_plan(inputs) == review
        if review.level in (None, "INFEASIBLE"):
            return
        n = review.duration_days
        total = sum((group.total_amount for group in review.groups), Decimal("0"))
        # Every cent of spendable_new is allocated, and savings come on top.
        assert total == review.spendable_budget
        assert review.savings_target + total == review.carry
        g = review.goal_remaining
        if review.days_to_target <= n:
            assert review.savings_target == g
        else:
            # Rounded up to the cent: never short, never a cent too much.
            exact = g * n / review.days_to_target
            assert review.savings_target >= exact
            assert review.savings_target - Decimal("0.01") < exact
        group_floor = daily_group_floors(
            dict(inputs.today_allocation), daily_pillar_floors(_capacity(inputs), n)
        )
        for group in review.groups:
            rows = group.daily_amount * (n - 1) + group.last_day_amount
            assert rows == group.total_amount
            assert group.daily_amount >= 0 and group.last_day_amount >= 0
            # No level, BELOW_FLOOR included, leaves a group under its envelope.
            assert group.total_amount >= group_floor[group.group_key] * n
        # No day of a pillar, the last one included, under its daily floor.
        for pillar, floor in daily_pillar_floors(_capacity(inputs), n).items():
            members = [g for g in review.groups if g.pillar == pillar]
            if members:
                assert sum(g.daily_amount for g in members) >= floor
                assert sum(g.last_day_amount for g in members) >= floor

    @pytest.mark.parametrize("seed", range(len(_RANDOM)))
    def test_a_purchase_rebalance_does_not_find_the_plan_below_its_floors(self, seed):
        """A purchase rebalance of the goal plan reads floors with n days."""
        inputs = _RANDOM[seed]
        review = review_goal_plan(inputs)
        if review.level in (None, "INFEASIBLE"):
            return
        n = review.duration_days
        for day, field in ((1, "daily_amount"), (n, "last_day_amount")):
            rows = tuple(
                PlanGroup(
                    group_key=group.group_key,
                    pillar=group.pillar,
                    daily_amount=getattr(group, field),
                    total_amount=group.total_amount,
                )
                for group in review.groups
            )
            today_total = sum((row.daily_amount for row in rows), Decimal("0"))
            # No purchase and exactly today's allocation left: no cut, so only
            # the floor checks of propose_rebalance decide.
            propose_rebalance(
                totals=PlanTotals(
                    spendable_budget=review.spendable_budget,
                    daily_allowance=review.daily_allowance,
                    survival_floor=review.survival_floor,
                    groups=rows,
                ),
                duration_days=n,
                current_day=day,
                purchase_amount=Decimal("0"),
                remaining_budget=today_total * (n - day + 1),
                capacity=_capacity(inputs),
            )

    @pytest.mark.parametrize(
        "inputs",
        [GoalPlanInputs.model_validate(case["inputs"]) for case in CASES] + _RANDOM,
    )
    def test_the_floor_flag_is_the_purchase_verdict_on_the_first_day(self, inputs):
        """The plan as stored, with nothing spent: A = spendable_new."""
        review = review_goal_plan(inputs)
        if review.level in (None, "INFEASIBLE"):
            return
        plan = BudgetPlan(
            id=1,
            title="goal",
            status="ACTIVE",
            total_income=review.total_income,
            duration_days=review.duration_days,
            savings_target=review.savings_target,
            fixed_expenses=review.fixed_new,
            start_date=review.start_date,
            spendable_budget=review.spendable_budget,
            daily_allowance=review.daily_allowance,
            survival_floor=review.survival_floor,
            plan_version=1,
            config_version="budget-engine-v1",
            groups=(),
        )
        verdict = evaluate_purchase_impact(
            plan=plan,
            current_day=1,
            amount=Decimal("0"),
            remaining_balance=review.spendable_budget,
        )

        assert review.below_floor is (verdict.risk_level == "BELOW_FLOOR")
