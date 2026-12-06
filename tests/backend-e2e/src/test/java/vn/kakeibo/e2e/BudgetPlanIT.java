package vn.kakeibo.e2e;

import io.restassured.path.json.config.JsonPathConfig;
import io.restassured.path.json.JsonPath;
import io.restassured.response.Response;
import java.math.BigDecimal;
import java.time.LocalDate;
import java.util.List;
import java.util.Map;
import java.util.UUID;
import java.util.stream.Stream;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.params.ParameterizedTest;
import org.junit.jupiter.params.provider.Arguments;
import org.junit.jupiter.params.provider.MethodSource;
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

    /** Setup answers whose figures are hard to round: see each label. */
    static Stream<Arguments> engineCases() {
        return Stream.of(
            engineCase("default split", "1000000.00", "0.00", "0.00", 30, 60, 15, 25, null),
            engineCase("half-up on every group", "1000.10", "0.00", "0.00", 4, 60, 15, 25, null),
            engineCase("odd ratios", "1000000.00", "0.00", "0.00", 7, 33, 33, 34, null),
            engineCase("largest amount, a year", "9999999999999.99", "123456789.01", "0.01",
                365, 37, 41, 22, null),
            engineCase("a few dong", "10.00", "0.00", "0.00", 3, 50, 25, 25, null),
            engineCase("a cent left over", "1234567.89", "0.00", "0.00", 31, 100, 0, 0, null),
            engineCase("no food", "777777.77", "1.11", "2.22", 13, 0, 50, 50, null),
            engineCase("one day", "500.00", "0.00", "0.00", 1, 60, 15, 25, null),
            engineCase("floor override", "8000000.00", "3000000.00", "2000000.00",
                30, 60, 15, 25, "12345.67"));
    }

    private static Arguments engineCase(String label, String income, String fixed, String savings,
            int days, int food, int transport, int lifestyle, String floor) {
        Map<String, Object> input = new java.util.HashMap<>(Map.of(
            "total_income", income,
            "fixed_expenses", fixed,
            "savings_target", savings,
            "duration_days", days,
            "start_date", "2026-11-01",
            "group_ratios", Map.of("food", food, "transport", transport, "lifestyle", lifestyle)));
        if (floor != null) {
            input.put("survival_floor_override", floor);
        }
        return Arguments.of(label, input);
    }

    /** Money as BigDecimal, so a large amount is compared to the cent. */
    private static JsonPath exact(Response response) {
        return response.jsonPath(JsonPathConfig.jsonPathConfig()
            .numberReturnType(JsonPathConfig.NumberReturnType.BIG_DECIMAL));
    }

    private static void same(Object expected, Object actual, String label) {
        assertEquals(0, new BigDecimal(expected.toString()).compareTo(new BigDecimal(actual.toString())),
            () -> label + ": expected " + expected + " but was " + actual);
    }

    /**
     * ADR 0017: create_budget_plan computes in SQL the plan /preview computes in
     * Python. The plan is read back from the database, every daily row too.
     */
    @ParameterizedTest(name = "{0}")
    @MethodSource("engineCases")
    void theDatabaseStoresThePlanThePreviewShows(String label, Map<String, Object> input) {
        Api api = Api.newUser();
        JsonPath preview = exact(expect(api.post(PLANS + "/preview", input), 200));
        JsonPath created = exact(expect(api.post(PLANS, input), 201));
        long planId = created.getLong("plan.id");
        // The create response shows the groups read back from the stored rows.
        List<Map<String, Object>> shown = created.getList("plan.groups");
        for (int i = 0; i < 3; i++) {
            Map<String, Object> expected = preview.<Map<String, Object>>getList("groups").get(i);
            assertEquals(expected.get("group_key"), shown.get(i).get("group_key"), label);
            same(expected.get("daily_amount"), shown.get(i).get("daily_amount"), label + " response daily");
            same(expected.get("total_amount"), shown.get(i).get("total_amount"), label + " response total");
        }
        JsonPath plan = exact(expect(api.get(PLANS + "/" + planId), 200));
        for (String field : List.of("spendable_budget", "daily_allowance", "survival_floor")) {
            same(preview.get(field), plan.get("plan." + field), label + " " + field);
        }
        assertEquals("ACTIVE", plan.getString("plan.status"));
        assertEquals(1, plan.getInt("plan.plan_version"));

        int days = (Integer) input.get("duration_days");
        LocalDate start = LocalDate.parse((String) input.get("start_date"));
        List<Map<String, Object>> rows =
            exact(expect(api.get(PLANS + "/" + planId + "/allocations"), 200)).getList("items");
        assertEquals(3 * days, rows.size(), label + ": one row per group and day");
        List<Map<String, Object>> groups = preview.getList("groups");
        assertEquals(3, groups.size());
        for (Map<String, Object> group : groups) {
            String key = (String) group.get("group_key");
            BigDecimal total = new BigDecimal(group.get("total_amount").toString());
            BigDecimal daily = new BigDecimal(group.get("daily_amount").toString());
            BigDecimal last = total.subtract(daily.multiply(BigDecimal.valueOf(days - 1)));
            BigDecimal sum = BigDecimal.ZERO;
            int seen = 0;
            for (Map<String, Object> row : rows) {
                if (!key.equals(row.get("group_key"))) {
                    continue;
                }
                int day = ((Number) row.get("day_index")).intValue();
                String where = label + " " + key + " day " + day;
                assertEquals(group.get("pillar"), row.get("pillar"), where);
                assertEquals(start.plusDays(day - 1).toString(), row.get("alloc_date"), where);
                same(day < days ? daily : last, row.get("amount"), where);
                sum = sum.add(new BigDecimal(row.get("amount").toString()));
                seen++;
            }
            assertEquals(days, seen, label + " " + key + ": every day");
            same(total, sum, label + " " + key + ": days sum to the group total");
        }
    }

    /**
     * A plan no client can delete must stay readable: every read keeps a day of
     * margin around the plan, so the first and last days the calendar allows
     * are refused, and the plans just inside them read back on every route.
     */
    @Test
    void aPlanAtTheEdgeOfTheCalendarIsRefusedOrStaysReadable() {
        for (String refused : List.of("0001-01-01", "9999-12-30")) {
            expect(Api.newUser().post(PLANS, Map.of(
                "total_income", "1000.00", "duration_days", 1, "start_date", refused)), 422);
        }
        for (String start : List.of("0001-01-02", "9999-12-29")) {
            Api api = Api.newUser();
            long planId = expect(api.post(PLANS, Map.of(
                "total_income", "1000.00", "duration_days", 1, "start_date", start)), 201)
                .jsonPath().getLong("plan.id");
            expect(api.get(PLANS + "/" + planId), 200);
            expect(api.get(PLANS + "/" + planId + "/allocations"), 200);
            expect(api.get(PLANS + "/" + planId + "/events"), 200);
            expect(api.get(PLANS), 200);
            expect(api.get(PLANS + "?active=true"), 200);
            expect(api.get(PLANS + "/current"), 200);
        }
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
