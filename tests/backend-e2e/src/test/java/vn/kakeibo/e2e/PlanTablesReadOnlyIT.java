package vn.kakeibo.e2e;

import io.restassured.response.Response;
import io.restassured.specification.RequestSpecification;
import java.util.HashMap;
import java.util.List;
import java.util.Map;
import java.util.UUID;
import org.junit.jupiter.api.Test;
import vn.kakeibo.e2e.support.Api;
import static org.junit.jupiter.api.Assertions.*;
import static vn.kakeibo.e2e.support.Api.*;

/**
 * ADR 0017: budget_plans and daily_allocations are read-only to clients, as
 * budget_plan_events already was (BudgetPlanProposalIT). A plan is written
 * only by the functions that check their caller, so a JWT cannot set an
 * allocation, a status or a version straight through PostgREST.
 */
class PlanTablesReadOnlyIT {
    private static final String PLANS = "/rest/v1/budget_plans";
    private static final String ALLOCATIONS = "/rest/v1/daily_allocations";
    private static final String CREATE = "/rest/v1/rpc/create_budget_plan";
    private static final String EXPIRE = "/rest/v1/rpc/expire_overdue_budget_plans";

    private static RequestSpecification anon() {
        return request(SUPABASE).header("apikey", ANON).auth().oauth2(ANON);
    }

    private static long plan(Api api) {
        return expect(api.post("/api/v1/budget-plans", Map.of(
            "total_income", "3000000.00",
            "duration_days", 30,
            "savings_target", "0.00",
            "fixed_expenses", "0.00"
        )), 201).jsonPath().getLong("plan.id");
    }

    /** Signed out PostgREST answers 401, signed in 403; the grant refuses both. */
    private static void refused(Response response, int status) {
        expect(response, status);
        assertEquals("42501", response.jsonPath().getString("code"));
        assertTrue(response.jsonPath().getString("message").startsWith("permission denied for table"),
            () -> "Unexpected error: " + response.asString());
    }

    private static Map<String, Object> createArguments() {
        Map<String, Object> arguments = new HashMap<>();
        arguments.put("p_title", "Kế hoạch");
        arguments.put("p_total_income", "1000000");
        arguments.put("p_duration_days", 10);
        arguments.put("p_savings_target", "0");
        arguments.put("p_fixed_expenses", "0");
        arguments.put("p_survival_floor_override", null);
        arguments.put("p_food_ratio", 60);
        arguments.put("p_transport_ratio", 15);
        arguments.put("p_lifestyle_ratio", 25);
        arguments.put("p_start_date", "2026-11-01");
        arguments.put("p_idempotency_key", UUID.randomUUID().toString());
        return arguments;
    }

    @Test
    void directWritesToThePlanTablesAreRefused() {
        Api owner = Api.newUser();
        long planId = plan(owner);
        String plan = PLANS + "?id=eq." + planId;
        String foodDayOne = ALLOCATIONS + "?plan_id=eq." + planId + "&day_index=eq.1&group_key=eq.food";
        Map<String, Object> newPlan = Map.of(
            "user_id", owner.userId, "total_income", "1", "duration_days", 1,
            "start_date", "2026-12-06", "spendable_budget", "1", "daily_allowance", "1");
        Map<String, Object> newRow = Map.of(
            "plan_id", planId, "day_index", 31, "alloc_date", "2026-12-06",
            "group_key", "food", "pillar", "needs", "amount", "50000000");

        refused(owner.databaseApi().body(newPlan).post(PLANS), 403);
        refused(owner.databaseApi().body(Map.of(
            "status", "REBALANCED", "plan_version", 99, "daily_allowance", "1")).patch(plan), 403);
        refused(owner.databaseApi().delete(plan), 403);
        refused(owner.databaseApi().body(newRow).post(ALLOCATIONS), 403);
        refused(owner.databaseApi().body(Map.of("amount", "9999999")).patch(foodDayOne), 403);
        refused(owner.databaseApi().delete(ALLOCATIONS + "?plan_id=eq." + planId), 403);

        refused(anon().body(newPlan).post(PLANS), 401);
        refused(anon().body(Map.of("plan_version", 99)).patch(plan), 401);
        refused(anon().delete(plan), 401);
        refused(anon().body(newRow).post(ALLOCATIONS), 401);
        refused(anon().body(Map.of("amount", "9999999")).patch(foodDayOne), 401);
        refused(anon().delete(ALLOCATIONS + "?plan_id=eq." + planId), 401);

        // Nothing changed: the API reads the plan as it was created.
        Response stored = expect(owner.get("/api/v1/budget-plans/" + planId), 200);
        assertEquals("ACTIVE", stored.jsonPath().getString("plan.status"));
        assertEquals(1, stored.jsonPath().getInt("plan.plan_version"));
        money(stored, "plan.daily_allowance", "100000");
        Response rows = expect(owner.get("/api/v1/budget-plans/" + planId + "/allocations"), 200);
        assertEquals(90, rows.jsonPath().getList("items").size());
        money(rows, "items.find { it.day_index == 1 && it.group_key == 'food' }.amount", "60000");
    }

    @Test
    void theOwnerReadsOnlyTheirOwnRows() {
        Api owner = Api.newUser();
        long planId = plan(owner);
        Api stranger = Api.newUser();

        assertEquals(1, expect(owner.databaseApi().get(PLANS + "?id=eq." + planId), 200)
            .jsonPath().getList("$").size());
        assertEquals(90, expect(owner.databaseApi().get(ALLOCATIONS + "?plan_id=eq." + planId), 200)
            .jsonPath().getList("$").size());
        assertEquals(List.of(), expect(stranger.databaseApi().get(PLANS + "?id=eq." + planId), 200)
            .jsonPath().getList("$"));
        assertEquals(List.of(), expect(stranger.databaseApi()
            .get(ALLOCATIONS + "?plan_id=eq." + planId), 200).jsonPath().getList("$"));
        refused(anon().get(PLANS + "?id=eq." + planId), 401);
        refused(anon().get(ALLOCATIONS + "?plan_id=eq." + planId), 401);
    }

    @Test
    void theCheckedFunctionsStillWriteForTheOwnerOnly() {
        Api owner = Api.newUser();
        Response created = expect(owner.databaseApi().body(createArguments()).post(CREATE), 200);
        long planId = created.jsonPath().getLong("id");
        assertEquals(owner.userId, created.jsonPath().getString("user_id"));
        assertEquals(30, expect(owner.databaseApi().get(ALLOCATIONS + "?plan_id=eq." + planId), 200)
            .jsonPath().getList("$").size());
        expect(owner.databaseApi().body(Map.of()).post(EXPIRE), 200);

        for (String rpc : List.of(CREATE, EXPIRE)) {
            Object body = rpc.equals(CREATE) ? createArguments() : Map.of();
            Response response = expect(anon().body(body).post(rpc), 401);
            assertEquals("42501", response.jsonPath().getString("code"));
        }
    }
}
