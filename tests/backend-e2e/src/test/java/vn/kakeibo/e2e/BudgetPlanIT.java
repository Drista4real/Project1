package vn.kakeibo.e2e;

import io.restassured.response.Response;
import java.time.LocalDate;
import java.util.List;
import java.util.Map;
import java.util.UUID;
import org.junit.jupiter.api.Test;
import vn.kakeibo.e2e.support.Api;
import static org.junit.jupiter.api.Assertions.*;
import static vn.kakeibo.e2e.support.Api.*;

/**
 * The budget engine against a real Postgres.
 *
 * A cut is applied only from a proposal the user tapped, through
 * {@code confirm_budget_plan_proposal} (ADR 0015, ADR 0016). Its version
 * conflict, idempotent replay and owner checks are proven against the same
 * database by {@code sql/confirm_budget_plan_proposal_test.sql}; the route that
 * took allocations from the client is gone.
 */
class BudgetPlanIT {
    private static final String PLANS = "/api/v1/budget-plans";

    /** A 30-day plan with no fixed costs and no savings. */
    private static Map<String, Object> planInput() {
        return Map.of(
            "total_income", "1000000.00",
            "duration_days", 30,
            "savings_target", "0.00",
            "fixed_expenses", "0.00"
        );
    }

    @Test
    void aPlanIsCreatedWithItsDailyProjection() {
        Api api = Api.newUser();
        Response created = expect(api.post(PLANS, planInput()), 201);
        long planId = created.jsonPath().getLong("plan.id");
        assertTrue(planId > 0);
        assertEquals(1, created.jsonPath().getInt("plan.plan_version"));
        assertEquals(3, created.jsonPath().getList("plan.groups").size());

        var allocations = expect(api.get(PLANS + "/" + planId + "/allocations"), 200);
        assertEquals(90, allocations.jsonPath().getList("items").size());
    }

    @Test
    void theRouteThatTookClientAllocationsIsGone() {
        Api api = Api.newUser();
        Response created = expect(api.post(PLANS, planInput()), 201);
        long planId = created.jsonPath().getLong("plan.id");

        Response refused = api.post(PLANS + "/" + planId + "/rebalance", Map.of(
            "expected_version", 1,
            "current_day", 1,
            "purchase_amount", "0",
            "allocations", List.of(Map.of(
                "group_key", "food", "pillar", "needs", "daily_amount", "1.00")),
            "idempotency_key", UUID.randomUUID().toString()));
        assertTrue(refused.statusCode() == 404 || refused.statusCode() == 405,
            () -> "API response: " + refused.statusCode() + " " + refused.asString());

        // Nothing was written: the plan keeps its version and has no event.
        var plan = expect(api.get(PLANS + "/" + planId), 200);
        assertEquals(1, plan.jsonPath().getInt("plan.plan_version"));
        var events = expect(api.get(PLANS + "/" + planId + "/events"), 200);
        assertEquals(0, events.jsonPath().getList("items").size());
    }

    @Test
    void aRepeatedIdempotencyKeyCreatesThePlanOnlyOnce() {
        Api api = Api.newUser();
        String key = UUID.randomUUID().toString();
        Map<String, Object> body = new java.util.HashMap<>(planInput());
        body.put("idempotency_key", key);

        Response first = expect(api.post(PLANS, body), 201);
        Response second = expect(api.post(PLANS, body), 201);

        assertEquals(first.jsonPath().getLong("plan.id"), second.jsonPath().getLong("plan.id"));

        var plans = expect(api.get(PLANS), 200);
        assertEquals(1, plans.jsonPath().getInt("total"));
    }

    @Test
    void anotherUsersPlanIsNotVisible() {
        Api owner = Api.newUser();
        Response created = expect(owner.post(PLANS, planInput()), 201);
        long planId = created.jsonPath().getLong("plan.id");
        Api stranger = Api.newUser();

        expect(stranger.get(PLANS + "/" + planId), 404);
    }

    @Test
    void aPlanThatSpendsNothingCannotCoverItsOwnCosts() {
        Api api = Api.newUser();
        // Fixed expenses equal the income, so there is nothing to spend.
        expect(api.post(PLANS, Map.of(
            "total_income", "1000000.00",
            "duration_days", 30,
            "savings_target", "0.00",
            "fixed_expenses", "1000000.00"
        )), 422);
    }

    @Test
    void aPlanStartsOnTheDayTheClientAskedFor() {
        Api api = Api.newUser();
        LocalDate start = LocalDate.now().plusDays(1);
        Response created = expect(api.post(PLANS, Map.of(
            "total_income", "1000000.00",
            "duration_days", 7,
            "savings_target", "0.00",
            "fixed_expenses", "0.00",
            "start_date", start.toString()
        )), 201);
        long planId = created.jsonPath().getLong("plan.id");
        assertEquals(start.toString(), created.jsonPath().getString("plan.start_date"));

        var allocations = expect(api.get(PLANS + "/" + planId + "/allocations"), 200);
        assertEquals(start.toString(),
            allocations.jsonPath().getString("items[0].alloc_date"));
    }
}
