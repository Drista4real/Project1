"""HTTP-level tests for the budget plan endpoints.

The endpoints are exercised through the real FastAPI app with the
repository dependency replaced, so the routing, the response models and the
service wiring are covered without a live Supabase project.
"""

from datetime import date
from decimal import Decimal
from unittest.mock import Mock
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from app.api.dependencies import UserContext, get_user_context
from app.api.v1.endpoints.budget_plans import (
    get_budget_plan_service,
    get_purchase_impact_service,
)
from app.domain.budget_plan import (
    BudgetPlan,
    DailyAllocation,
    PlanGroup,
)
from app.main import app


class FakeBudgetPlanRepository:
    """An in-memory plan store."""

    def __init__(self) -> None:
        self.plans = {
            1: BudgetPlan(
                id=1,
                title="Kế hoạch tháng",
                status="ACTIVE",
                total_income=Decimal("8000000"),
                duration_days=7,
                savings_target=Decimal("1000000"),
                fixed_expenses=Decimal("1400000"),
                start_date=date(2026, 11, 1),
                spendable_budget=Decimal("5600000"),
                daily_allowance=Decimal("800000"),
                survival_floor=Decimal("200000"),
                plan_version=1,
                config_version="budget-engine-v1",
                goal_id=7,
                groups=(
                    PlanGroup(
                        group_key="food",
                        pillar="needs",
                        daily_amount=Decimal("480000"),
                        total_amount=Decimal("3360000"),
                    ),
                ),
            )
        }

    def get(self, plan_id: int) -> BudgetPlan:
        return self.plans[plan_id]

    def list_plans(self, active_only: bool, limit: int, offset: int) -> dict:
        items = list(self.plans.values())
        if active_only:
            items = [plan for plan in items if plan.status in {"ACTIVE", "REBALANCED"}]
        return {
            "items": items[offset : offset + limit],
            "total": len(items),
            "limit": limit,
            "offset": offset,
        }

    def allocations(self, plan_id: int) -> list[DailyAllocation]:
        return [
            DailyAllocation(
                day_index=1,
                alloc_date=date(2026, 11, 1),
                group_key="food",
                pillar="needs",
                amount=Decimal("480000"),
                actual_spent=Decimal("0"),
            )
        ]

    def events(self, plan_id: int) -> list:
        return []


@pytest.fixture
def client(monkeypatch):
    """A test client whose plan service uses the in-memory store."""
    from app.application.budget_plan import BudgetPlanService

    repository = FakeBudgetPlanRepository()
    service = BudgetPlanService(repository)

    async def fake_context():
        yield UserContext(client=None, user_id="user-1")

    app.dependency_overrides[get_user_context] = fake_context
    app.dependency_overrides[get_budget_plan_service] = lambda: service
    app.dependency_overrides[get_purchase_impact_service] = lambda: service
    with TestClient(app) as test_client:
        yield test_client
    app.dependency_overrides.clear()


class TestBudgetPlanEndpoints:
    """The read endpoints of the deterministic budget engine."""

    def test_the_plans_are_listed(self, client):
        response = client.get("/api/v1/budget-plans")
        assert response.status_code == 200
        body = response.json()
        assert body["total"] == 1
        assert body["items"][0]["id"] == 1

    def test_the_pagination_window_is_honoured(self, client):
        response = client.get("/api/v1/budget-plans?limit=1&offset=1")
        assert response.status_code == 200
        assert response.json()["items"] == []

    def test_only_active_plans_are_listed(self, client):
        response = client.get("/api/v1/budget-plans?active=true")
        assert response.status_code == 200
        assert response.json()["total"] == 1

    def test_one_plan_is_returned(self, client):
        response = client.get("/api/v1/budget-plans/1")
        assert response.status_code == 200
        assert response.json()["plan"]["id"] == 1

    def test_the_allocations_of_a_plan_are_listed(self, client):
        response = client.get("/api/v1/budget-plans/1/allocations")
        assert response.status_code == 200
        assert response.json()["items"][0]["day_index"] == 1

    def test_the_events_of_a_plan_are_listed(self, client):
        response = client.get("/api/v1/budget-plans/1/events")
        assert response.status_code == 200
        assert response.json()["items"] == []


class TestTheArbitraryRebalanceIsGone:
    """Only a tapped proposal applies a cut (ADR 0016), so no route takes
    allocations from the client and nothing reaches ``rebalance_plan``."""

    PATH = "/api/v1/budget-plans/{plan_id}/rebalance"

    def test_posting_allocations_finds_no_route_and_calls_no_rpc(self):
        database = Mock()

        async def fake_context():
            yield UserContext(client=database, user_id="user-1")

        app.dependency_overrides[get_user_context] = fake_context
        try:
            with TestClient(app) as test_client:
                response = test_client.post(
                    self.PATH.format(plan_id=1),
                    json={
                        "expected_version": 1,
                        "current_day": 1,
                        "allocations": [
                            {
                                "group_key": "food",
                                "pillar": "needs",
                                "daily_amount": "1",
                            }
                        ],
                        "idempotency_key": str(uuid4()),
                    },
                )
        finally:
            app.dependency_overrides.clear()
        assert response.status_code in {404, 405}
        database.rpc.assert_not_called()

    def test_the_route_is_not_in_the_openapi_schema(self):
        assert self.PATH not in app.openapi()["paths"]


class TestThePlanApiShowsTheGoal:
    """A goal plan's goal reaches every plan response (ADR 0018)."""

    def test_the_generated_schema_has_a_goal_id(self):
        schemas = app.openapi()["components"]["schemas"]

        goal_id = schemas["BudgetPlan"]["properties"]["goal_id"]
        assert {"type": "integer"} in goal_id["anyOf"]
        assert "goal_id" not in schemas["BudgetPlan"].get("required", [])
        # The three responses carry the plan model itself.
        assert "BudgetPlan" in str(schemas["PlanResponse"]["properties"]["plan"])
        assert "BudgetPlan" in str(schemas["CurrentPlanResponse"]["properties"]["plan"])
        assert "BudgetPlan" in str(schemas["PlanListResponse"]["properties"]["items"])

    def test_a_plan_and_the_list_return_the_goal(self, client):
        plan = client.get("/api/v1/budget-plans/1").json()["plan"]
        listed = client.get("/api/v1/budget-plans").json()["items"][0]

        assert plan["goal_id"] == 7
        assert listed["goal_id"] == 7


class TestCurrentPlanEndpoint:
    """`/current` is a fixed path, so it is never read as a plan id."""

    def _client(self, today: date) -> TestClient:
        from app.application.budget_plan import BudgetPlanService

        service = BudgetPlanService(FakeBudgetPlanRepository(), today=lambda: today)

        async def fake_context():
            yield UserContext(client=None, user_id="user-1")

        app.dependency_overrides[get_user_context] = fake_context
        app.dependency_overrides[get_budget_plan_service] = lambda: service
        return TestClient(app)

    def teardown_method(self):
        app.dependency_overrides.clear()

    def test_the_current_plan_is_returned(self):
        response = self._client(date(2026, 11, 7)).get(
            "/api/v1/budget-plans/current"
        )
        assert response.status_code == 200
        assert response.json()["plan"]["id"] == 1

    def test_no_current_plan_is_null(self):
        response = self._client(date(2026, 11, 8)).get(
            "/api/v1/budget-plans/current"
        )
        assert response.status_code == 200
        assert response.json() == {"plan": None}
