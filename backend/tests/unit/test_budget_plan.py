"""Tests for the deterministic budget engine domain calculations."""

from datetime import date
from decimal import Decimal
from uuid import uuid4

import pytest

from app.application.budget_plan import validate_rebalance_payload
from app.domain.budget_plan import (
    BudgetPlan,
    EnvelopeCapacity,
    GroupRatios,
    RebalanceInfeasible,
    build_daily_allocations,
    compute_plan_totals,
    daily_group_amounts,
    evaluate_purchase_impact,
    propose_rebalance,
)
from app.domain.transactions import TransactionError


def _totals(
    income: str = "8000000",
    fixed: str = "3000000",
    savings: str = "2000000",
    days: int = 30,
    ratios: GroupRatios | None = None,
    floor: str | None = None,
):
    return compute_plan_totals(
        total_income=Decimal(income),
        fixed_expenses=Decimal(fixed),
        savings_target=Decimal(savings),
        duration_days=days,
        group_ratios=ratios or GroupRatios(),
        survival_floor_override=Decimal(floor) if floor else None,
    )


class TestPlanTotals:
    """Deterministic plan derivation."""

    def test_spendable_budget_and_daily_allowance(self):
        totals = _totals()
        assert totals.spendable_budget == Decimal("3000000.00")
        assert totals.daily_allowance == Decimal("100000.00")

    def test_survival_floor_defaults_to_fixed_expenses_per_day(self):
        totals = _totals()
        assert totals.survival_floor == Decimal("100000.00")

    def test_survival_floor_override_is_used(self):
        totals = _totals(floor="70000")
        assert totals.survival_floor == Decimal("70000.00")

    def test_group_split_sums_to_spendable_budget(self):
        totals = _totals()
        assert sum(group.total_amount for group in totals.groups) == Decimal(
            "3000000.00"
        )

    def test_group_split_follows_default_ratios(self):
        totals = _totals()
        by_key = {group.group_key: group.total_amount for group in totals.groups}
        assert by_key["food"] == Decimal("1800000.00")
        assert by_key["transport"] == Decimal("450000.00")
        assert by_key["lifestyle"] == Decimal("750000.00")

    def test_group_split_honours_custom_ratios(self):
        totals = _totals(
            ratios=GroupRatios(food=50, transport=20, lifestyle=30)
        )
        by_key = {group.group_key: group.total_amount for group in totals.groups}
        assert by_key["food"] == Decimal("1500000.00")
        assert by_key["transport"] == Decimal("600000.00")
        assert by_key["lifestyle"] == Decimal("900000.00")

    def test_non_positive_spendable_budget_is_rejected(self):
        with pytest.raises(ValueError, match="must exceed"):
            _totals(income="3000000", fixed="3000000", savings="2000000")

    def test_ratios_must_sum_to_100(self):
        with pytest.raises(ValueError, match="add up to 100"):
            GroupRatios(food=50, transport=20, lifestyle=25)


class TestDailyAllocations:
    """Per-day projection."""

    def test_daily_amounts_sum_back_to_the_total(self):
        amounts = daily_group_amounts(Decimal("1000000.00"), 30)
        assert len(amounts) == 30
        assert sum(amounts) == Decimal("1000000.00")

    def test_allocations_cover_every_group_and_day(self):
        totals = _totals()
        allocations = build_daily_allocations(
            totals=totals, duration_days=30, start_date=date(2026, 11, 1)
        )
        assert len(allocations) == 90
        assert {item.group_key for item in allocations} == {
            "food",
            "transport",
            "lifestyle",
        }
        assert allocations[0].alloc_date == date(2026, 11, 1)

    def test_allocation_totals_match_the_plan(self):
        totals = _totals()
        allocations = build_daily_allocations(
            totals=totals, duration_days=30, start_date=date(2026, 11, 1)
        )
        for group in totals.groups:
            spent = sum(
                item.amount
                for item in allocations
                if item.group_key == group.group_key
            )
            assert spent == group.total_amount


def _plan(**overrides) -> BudgetPlan:
    totals = _totals()
    payload = {
        "id": 42,
        "title": "Kế hoạch chi tiêu",
        "status": "ACTIVE",
        "total_income": Decimal("8000000"),
        "duration_days": 30,
        "savings_target": Decimal("2000000"),
        "fixed_expenses": Decimal("3000000"),
        "start_date": date(2026, 11, 1),
        "spendable_budget": Decimal("3000000"),
        "daily_allowance": Decimal("100000"),
        "survival_floor": Decimal("100000"),
        "plan_version": 1,
        "config_version": "budget-engine-v1",
        "groups": totals.groups,
    }
    payload.update(overrides)
    return BudgetPlan(**payload)


class TestPurchaseImpact:
    """Pre-purchase classification."""

    def test_missing_history_reports_insufficient_data(self):
        result = evaluate_purchase_impact(
            plan=_plan(), current_day=3, amount=Decimal("800000"),
            remaining_balance=None,
        )
        assert result.level == "INSUFFICIENT_DATA"
        assert result.daily_allowance_after is None

    def test_small_purchase_is_safe(self):
        result = evaluate_purchase_impact(
            plan=_plan(survival_floor=Decimal("50000")),
            current_day=3,
            amount=Decimal("100000"),
            remaining_balance=Decimal("2800000"),
        )
        assert result.level == "SAFE"
        assert result.daily_allowance_after is not None

    def test_default_survival_floor_equals_the_daily_allowance(self):
        # The default floor is fixed expenses per day, so every purchase that
        # lowers the daily allowance is critical. The user can override it.
        result = evaluate_purchase_impact(
            plan=_plan(),
            current_day=3,
            amount=Decimal("100000"),
            remaining_balance=Decimal("2800000"),
        )
        assert result.level == "CRITICAL_DANGER"

    def test_purchase_below_survival_floor_is_critical(self):
        result = evaluate_purchase_impact(
            plan=_plan(survival_floor=Decimal("70000")),
            current_day=3,
            amount=Decimal("1000000"),
            remaining_balance=Decimal("2800000"),
        )
        assert result.level == "CRITICAL_DANGER"

    # Pins the current engine, which follows the matrix in
    # docs/DYNAMIC_BUDGET_SPEC.md §5.5: a purchase that leaves the daily
    # allowance above the plan's is a warning, one that lowers it is safe.
    # The spec's own examples in §5.3 and §6.3.2 classify D_new = 74.074 < D_i
    # as WARNING_REBALANCE_NEEDED, the opposite. This records what the engine
    # does today; it does not decide which reading is right.
    @pytest.mark.parametrize(
        ("amount", "level", "daily_after"),
        [
            (Decimal("100000"), "WARNING_REBALANCE_NEEDED", Decimal("103571.43")),
            (Decimal("1000000"), "SAFE", Decimal("71428.57")),
        ],
        ids=["allowance-rises-warns", "allowance-falls-is-safe"],
    )
    def test_current_levels_are_inverted_against_the_spec_examples(
        self, amount: Decimal, level: str, daily_after: Decimal
    ):
        # Nothing spent on days 1 and 2, so R = B_spendable and n = 30 - 3 + 1.
        result = evaluate_purchase_impact(
            plan=_plan(survival_floor=Decimal("70000")),
            current_day=3,
            amount=amount,
            remaining_balance=Decimal("3000000"),
        )
        assert result.remaining_days == 28
        assert result.daily_allowance_after == daily_after
        assert result.level == level

    def test_large_purchase_example_falls_below_the_default_floor(self):
        # Worked example in §3 of the large-purchase rebalance draft: 400.000
        # spent in the first four days leaves R = 2.600.000 on day 5.
        result = evaluate_purchase_impact(
            plan=_plan(),
            current_day=5,
            amount=Decimal("1500000"),
            remaining_balance=Decimal("2600000"),
        )
        assert result.remaining_days == 26
        assert result.daily_allowance_after == Decimal("42307.69")
        assert result.level == "CRITICAL_DANGER"

    def test_day_outside_plan_is_rejected(self):
        with pytest.raises(ValueError, match="inside the plan"):
            evaluate_purchase_impact(
                plan=_plan(), current_day=31, amount=Decimal("1000"),
                remaining_balance=Decimal("1000"),
            )


class TestPurchaseImpactDetails:
    """The simulation reports the large purchase label, the floor risk and R.

    The plan grants B_spendable = 3,000,000 over 30 days; on day 5, n = 26.
    """

    @staticmethod
    def _impact(amount: str, remaining: str | None = "2600000", **plan):
        return evaluate_purchase_impact(
            plan=_plan(**plan),
            current_day=5,
            amount=Decimal(amount),
            remaining_balance=Decimal(remaining) if remaining is not None else None,
        )

    @pytest.mark.parametrize(
        ("amount", "daily_allowance", "expensive"),
        [
            # 3 x D_current = 150,000 is below 10% x B_spendable = 300,000.
            pytest.param("150000", "50000", True, id="equal-to-3x-daily"),
            pytest.param("149999.99", "50000", False, id="just-below-3x-daily"),
            # 10% x B_spendable = 300,000 is below 3 x D_current = 600,000.
            pytest.param("300000", "200000", True, id="equal-to-10pct-budget"),
            pytest.param("299999.99", "200000", False, id="just-below-10pct-budget"),
        ],
    )
    def test_a_purchase_is_expensive_from_either_threshold_inclusive(
        self, amount, daily_allowance, expensive
    ):
        result = self._impact(amount, daily_allowance=Decimal(daily_allowance))

        assert result.is_expensive is expensive

    def test_the_large_purchase_policy_is_versioned(self):
        assert self._impact("100000").large_purchase_policy == "large-purchase-v1"

    def test_the_label_is_known_without_a_balance(self):
        result = self._impact("1500000", remaining=None)

        assert result.level == "INSUFFICIENT_DATA"
        assert result.is_expensive is True
        assert result.remaining_balance is None
        assert result.daily_capacity is None
        assert result.risk_level is None
        assert result.needs_rebalance is None
        assert result.remaining_days == 26

    def test_the_worked_example_reports_r_n_and_capacity(self):
        result = self._impact("1500000")

        assert result.remaining_balance == Decimal("2600000")
        assert result.remaining_days == 26
        assert result.daily_capacity == Decimal("42307.69")
        assert result.is_expensive is True
        assert result.risk_level == "BELOW_FLOOR"
        assert result.needs_rebalance is True
        assert result.level == "CRITICAL_DANGER"

    def test_spending_less_than_the_pace_needs_no_rebalance(self):
        # E = 100,000 by day 5: A = 2,800,000 is 107,692.31 a day.
        result = self._impact("100000", remaining="2900000")

        assert result.daily_capacity == Decimal("107692.31")
        assert result.needs_rebalance is False
        assert result.risk_level == "NORMAL"

    def test_spending_more_than_the_pace_falls_below_the_floor(self):
        # E = 1,000,000 by day 5: A = 1,900,000 is 73,076.92 a day.
        result = self._impact("100000", remaining="2000000")

        assert result.daily_capacity == Decimal("73076.92")
        assert result.needs_rebalance is True
        assert result.risk_level == "BELOW_FLOOR"

    def test_a_capacity_equal_to_the_allocation_and_floor_is_normal(self):
        # A = 2,600,000 over 26 days is exactly the 100,000 of the groups.
        result = self._impact("100000", remaining="2700000")

        assert result.daily_capacity == Decimal("100000.00")
        assert result.needs_rebalance is False
        assert result.risk_level == "NORMAL"

    def test_one_cent_below_the_floor_over_remaining_days_is_at_risk(self):
        # A = 2,599,999.99 over 26 days: exact capacity is below 100,000,
        # although rounding to cents displays 100,000.00.
        result = self._impact("100000.01", remaining="2700000")

        assert result.risk_level == "BELOW_FLOOR"
        assert result.needs_rebalance is True
        assert result.level == "CRITICAL_DANGER"

    # The floor is 50,000 here so it differs from the 100,000 allocation.
    # Every comparison uses A = R - P against n x threshold; only the shown
    # capacity is rounded.
    @pytest.mark.parametrize(
        ("remaining", "amount", "shown", "risk", "needs", "level"),
        [
            pytest.param(
                "2700000",
                "100000.01",
                "100000.00",
                "NORMAL",
                True,
                "SAFE",
                id="a-cent-below-the-allocation",
            ),
            pytest.param(
                "2700000",
                "99999.99",
                "100000.00",
                "NORMAL",
                False,
                "WARNING_REBALANCE_NEEDED",
                id="a-cent-above-the-allocation",
            ),
            pytest.param(
                "1400000",
                "100000.01",
                "50000.00",
                "BELOW_FLOOR",
                True,
                "CRITICAL_DANGER",
                id="a-cent-below-the-floor",
            ),
            pytest.param(
                "1400000",
                "100000",
                "50000.00",
                "NORMAL",
                True,
                "SAFE",
                id="exactly-the-floor",
            ),
        ],
    )
    def test_comparisons_use_the_unrounded_capacity(
        self, remaining, amount, shown, risk, needs, level
    ):
        result = self._impact(
            amount, remaining=remaining, survival_floor=Decimal("50000")
        )

        assert result.daily_capacity == Decimal(shown)
        assert result.risk_level == risk
        assert result.needs_rebalance is needs
        assert result.level == level

    def test_a_negative_remaining_balance_is_reported_as_is(self):
        result = self._impact("100000", remaining="-6000000")

        assert result.remaining_balance == Decimal("-6000000")
        assert result.daily_capacity == Decimal("-234615.38")
        assert result.risk_level == "BELOW_FLOOR"
        assert result.needs_rebalance is True
        assert result.level == "CRITICAL_DANGER"

    def test_the_source_revision_is_unknown_until_revisions_exist(self):
        result = self._impact("100000")

        assert result.source_revision is None
        assert "source_revision" in result.model_dump()


class TestProposeRebalance:
    """Deterministic rebalance proposals."""

    def _capacity(self, **pillars) -> dict[str, EnvelopeCapacity]:
        capacity = {
            pillar: EnvelopeCapacity(pillar=pillar) for pillar in pillars
        }
        for pillar, amount in pillars.items():
            capacity[pillar] = EnvelopeCapacity(
                pillar=pillar, category_limit_total=Decimal(amount)
            )
        return capacity

    def test_purchase_reduces_the_cuttable_pillar_first(self):
        totals = _totals()
        proposal = propose_rebalance(
            totals=totals,
            duration_days=30,
            current_day=3,
            purchase_amount=Decimal("800000"),
            remaining_budget=Decimal("2900000"),
            capacity={},
        )
        after = {item.group_key: item.daily_amount for item in proposal.allocations}
        # The wants pillar absorbs the cut first; needs stays untouched.
        assert after["lifestyle"] == Decimal("0.00")
        assert after["food"] == Decimal("60000.00")
        assert after["transport"] == Decimal("15000.00")
        assert proposal.daily_allowance_after == Decimal("75000.00")

    def test_needs_is_cut_only_after_the_cuttable_pillars(self):
        totals = _totals()
        proposal = propose_rebalance(
            totals=totals,
            duration_days=30,
            current_day=3,
            purchase_amount=Decimal("800000"),
            remaining_budget=Decimal("2600000"),
            capacity={},
        )
        after = {item.group_key: item.daily_amount for item in proposal.allocations}
        assert after["lifestyle"] == Decimal("0.00")
        assert after["food"] < Decimal("60000.00")
        assert after["transport"] < Decimal("15000.00")

    def test_funded_pillar_cannot_be_zeroed(self):
        totals = _totals()
        capacity = self._capacity(wants=Decimal("900000"))
        with pytest.raises(RebalanceInfeasible):
            propose_rebalance(
                totals=totals,
                duration_days=30,
                current_day=3,
                purchase_amount=Decimal("800000"),
                remaining_budget=Decimal("2600000"),
                capacity=capacity,
            )

    def test_purchase_beyond_the_plan_is_infeasible(self):
        totals = _totals()
        with pytest.raises(RebalanceInfeasible):
            propose_rebalance(
                totals=totals,
                duration_days=30,
                current_day=3,
                purchase_amount=Decimal("100000000"),
                remaining_budget=Decimal("2600000"),
                capacity={},
            )

    def test_proposal_is_deterministic(self):
        totals = _totals()
        first = propose_rebalance(
            totals=totals,
            duration_days=30,
            current_day=3,
            purchase_amount=Decimal("400000"),
            remaining_budget=Decimal("2600000"),
            capacity={},
        )
        second = propose_rebalance(
            totals=totals,
            duration_days=30,
            current_day=3,
            purchase_amount=Decimal("400000"),
            remaining_budget=Decimal("2600000"),
            capacity={},
        )
        assert first.allocations == second.allocations
        assert first.daily_allowance_after == second.daily_allowance_after

    def test_daily_allowance_matches_the_remaining_budget(self):
        totals = _totals()
        proposal = propose_rebalance(
            totals=totals,
            duration_days=30,
            current_day=3,
            purchase_amount=Decimal("400000"),
            remaining_budget=Decimal("2600000"),
            capacity={},
        )
        assert proposal.remaining_days == 28
        expected = (Decimal("2600000") - Decimal("400000")) / 28
        assert proposal.daily_allowance_after == expected.quantize(Decimal("0.01"))


class TestUnallocatedMoney:
    """Money left after the purchase that no group is given is reported apart.

    The plan grants 100,000 a day (food 60,000, transport 15,000, lifestyle
    25,000). A capacity above that is not handed out to the groups.
    """

    @staticmethod
    def _propose(remaining: str, amount: str, current_day: int = 5):
        return propose_rebalance(
            totals=_totals(),
            duration_days=30,
            current_day=current_day,
            purchase_amount=Decimal(amount),
            remaining_budget=Decimal(remaining),
            capacity={},
        )

    def test_capacity_above_the_allocation_is_unallocated(self):
        # Spent only 100,000 by day 5: A = 2,800,000 over 26 days is 107,692.31
        # a day, while the groups keep their 100,000.
        proposal = self._propose("2900000", "100000")

        assert proposal.daily_allowance_after == Decimal("100000.00")
        assert proposal.unallocated_amount == Decimal("200000.00")

    def test_a_cut_to_an_exact_capacity_leaves_nothing_unallocated(self):
        # A = 2,100,000 over 28 days is exactly 75,000 a day.
        proposal = self._propose("2900000", "800000", current_day=3)

        assert proposal.daily_allowance_after == Decimal("75000.00")
        assert proposal.unallocated_amount == Decimal("0.00")

    def test_the_rounding_remainder_of_a_cut_is_reported_as_is(self):
        # A = 2,200,000 over 28 days rounds to 78,571.43 a day, which hands
        # out 2,200,000.04: four cents more than A.
        proposal = self._propose("2600000", "400000", current_day=3)

        assert proposal.daily_allowance_after == Decimal("78571.43")
        assert proposal.unallocated_amount == Decimal("-0.04")

    def test_one_cent_shortfall_agrees_with_the_proposed_cut(self):
        # A = 2,599,999.99 over 26 days, one cent short of today's allocation.
        # The simulation uses exact A; the proposal rounds its target to
        # 100,000.00 and currently leaves the groups unchanged.
        remaining = Decimal("2700000")
        price = Decimal("100000.01")
        impact = evaluate_purchase_impact(
            plan=_plan(survival_floor=Decimal("50000")),
            current_day=5,
            amount=price,
            remaining_balance=remaining,
        )
        proposal = propose_rebalance(
            totals=_totals(floor="50000"),
            duration_days=30,
            current_day=5,
            purchase_amount=price,
            remaining_budget=remaining,
            capacity={},
        )

        assert impact.needs_rebalance is (
            proposal.daily_allowance_after < proposal.daily_allowance_before
        )


class TestOneDecisionForSimulationAndProposal:
    """Simulation and proposal decide a cut from the same unrounded A = R - P.

    Today's allocation is 100,000 a day (food 60,000, transport 15,000,
    lifestyle 25,000) and n = 26 on day 5 of the 30-day plan.
    """

    @staticmethod
    def _both(remaining: str, price: str):
        impact = evaluate_purchase_impact(
            plan=_plan(survival_floor=Decimal("50000")),
            current_day=5,
            amount=Decimal(price),
            remaining_balance=Decimal(remaining),
        )
        proposal = propose_rebalance(
            totals=_totals(floor="50000"),
            duration_days=30,
            current_day=5,
            purchase_amount=Decimal(price),
            remaining_budget=Decimal(remaining),
            capacity={},
        )
        return impact, proposal

    @pytest.mark.parametrize(
        ("remaining", "price", "cut"),
        [
            # A = 2,599,999.99: one cent short of 26 x 100,000.
            pytest.param("2700000", "100000.01", True, id="one-cent-short"),
            # A = 2,600,000.00: exactly the allocation.
            pytest.param("2700000", "100000", False, id="exactly-the-allocation"),
            # A = 2,600,000.01: one cent over.
            pytest.param("2700000", "99999.99", False, id="one-cent-over"),
            # A = 1,300,000: a deep cut.
            pytest.param("2700000", "1400000", True, id="deep-cut"),
        ],
    )
    def test_both_paths_make_the_same_decision(self, remaining, price, cut):
        impact, proposal = self._both(remaining, price)

        assert impact.needs_rebalance is cut
        assert (proposal.daily_allowance_after < proposal.daily_allowance_before) is cut

    def test_a_one_cent_shortfall_cuts_a_cent_and_reports_the_rest(self):
        impact, proposal = self._both("2700000", "100000.01")

        # The written allocation drops to 99,999.99 a day: 26 days hand out
        # 2,599,999.74 of A = 2,599,999.99.
        assert proposal.daily_allowance_after == Decimal("99999.99")
        assert proposal.unallocated_amount == Decimal("0.25")
        # The simulation still shows the capacity rounded for display.
        assert impact.daily_capacity == Decimal("100000.00")

    def test_a_one_cent_shortfall_is_infeasible_at_every_category_floor(self):
        # Today's 100,000 is exactly funded by needs 75,000 and wants 25,000;
        # the shared decision asks for a cut, but no group can give up a cent.
        capacity = {
            "needs": EnvelopeCapacity(
                pillar="needs", category_limit_total=Decimal("2250000")
            ),
            "wants": EnvelopeCapacity(
                pillar="wants", category_limit_total=Decimal("750000")
            ),
        }

        with pytest.raises(RebalanceInfeasible):
            propose_rebalance(
                totals=_totals(floor="50000"),
                duration_days=30,
                current_day=5,
                purchase_amount=Decimal("100000.01"),
                remaining_budget=Decimal("2700000"),
                capacity=capacity,
            )


def _rebalance_payload(**overrides) -> dict:
    """A valid rebalance body as the client sends it."""
    payload = {
        "plan_id": 42,
        "expected_version": 3,
        "current_day": 2,
        "purchase_amount": "0",
        "allocations": [
            {
                "group_key": "food",
                "pillar": "needs",
                "daily_amount": "480000.00",
            }
        ],
        "idempotency_key": str(uuid4()),
    }
    payload.update(overrides)
    return payload


class TestRebalancePayloadValidation:
    """The payload is validated before anything is written."""

    def test_a_valid_payload_is_accepted(self):
        request = validate_rebalance_payload(_rebalance_payload())
        assert request.plan_id == 42
        assert request.expected_version == 3
        assert request.allocations[0].group_key == "food"

    def test_a_missing_expected_version_is_refused(self):
        payload = _rebalance_payload()
        del payload["expected_version"]
        with pytest.raises(TransactionError) as caught:
            validate_rebalance_payload(payload)
        assert caught.value.status == 422

    def test_a_missing_idempotency_key_is_refused(self):
        payload = _rebalance_payload()
        del payload["idempotency_key"]
        with pytest.raises(TransactionError) as caught:
            validate_rebalance_payload(payload)
        assert caught.value.status == 422

    def test_an_unknown_field_is_refused(self):
        payload = _rebalance_payload(user_id="someone-else")
        with pytest.raises(TransactionError) as caught:
            validate_rebalance_payload(payload)
        assert caught.value.status == 422

    def test_a_version_below_one_is_refused(self):
        payload = _rebalance_payload(expected_version=0)
        with pytest.raises(TransactionError) as caught:
            validate_rebalance_payload(payload)
        assert caught.value.status == 422

    def test_an_empty_allocation_list_is_refused(self):
        payload = _rebalance_payload(allocations=[])
        with pytest.raises(TransactionError) as caught:
            validate_rebalance_payload(payload)
        assert caught.value.status == 422

    def test_a_negative_daily_amount_is_refused(self):
        payload = _rebalance_payload(
            allocations=[
                {
                    "group_key": "food",
                    "pillar": "needs",
                    "daily_amount": "-1.00",
                }
            ]
        )
        with pytest.raises(TransactionError) as caught:
            validate_rebalance_payload(payload)
        assert caught.value.status == 422
