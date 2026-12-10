package vn.kakeibo.e2e;

import io.restassured.response.Response;
import io.restassured.specification.RequestSpecification;
import java.time.LocalDate;
import java.time.ZoneId;
import java.util.HashMap;
import java.util.List;
import java.util.Map;
import java.util.UUID;
import org.junit.jupiter.api.Test;
import vn.kakeibo.e2e.support.Api;
import static org.junit.jupiter.api.Assertions.*;
import static vn.kakeibo.e2e.support.Api.*;

/**
 * Proposals and finance revisions (202611290001) reached straight through
 * PostgREST, the path a signed-in user can take without the API.
 */
class BudgetPlanProposalIT {
    private static final String CREATE = "/rest/v1/rpc/create_budget_plan_proposal";
    private static final String CANCEL = "/rest/v1/rpc/cancel_budget_plan_proposal";
    private static final String PROPOSALS = "/rest/v1/budget_plan_proposals";
    private static final String REVISIONS = "/rest/v1/finance_revisions";
    private static final String EVENTS = "/rest/v1/budget_plan_events";
    private static final String HEX = "a".repeat(64);

    private static long plan(Api api) {
        return expect(api.post("/api/v1/budget-plans", Map.of(
            "total_income", "1000000.00",
            "duration_days", 30,
            "savings_target", "0.00",
            "fixed_expenses", "0.00"
        )), 201).jsonPath().getLong("plan.id");
    }

    /** The caller's revision; no row yet reads as 0, as the function does. */
    private static long revision(Api api) {
        List<Object> rows = expect(api.databaseApi().get(REVISIONS + "?select=revision"), 200)
            .jsonPath().getList("revision");
        return rows.isEmpty() ? 0 : ((Number) rows.get(0)).longValue();
    }

    private static Map<String, Object> proposal(long planId, int version, long revision,
            String kind, String key, String fingerprint) {
        Map<String, Object> body = new HashMap<>();
        body.put("p_kind", kind);
        body.put("p_plan_id", planId);
        body.put("p_plan_version", version);
        body.put("p_source_revision", revision);
        body.put("p_local_date", LocalDate.now(ZoneId.of("Asia/Ho_Chi_Minh")).toString());
        body.put("p_amount", "100000.00");
        body.put("p_options", List.of(Map.of("option_id", "CANCEL", "action", "CANCEL")));
        body.put("p_digest", HEX);
        body.put("p_algorithm_version", "rebalance-proposal-v1");
        body.put("p_floor_acknowledgement_required", false);
        body.put("p_idempotency_key", key);
        body.put("p_request_fingerprint", fingerprint);
        body.put("p_group_key", "lifestyle");
        return body;
    }

    private static Response create(Api api, Map<String, Object> body) {
        return api.databaseApi().body(body).post(CREATE);
    }

    private static String created(Api api, long planId) {
        Map<String, Object> body = proposal(planId, 1, revision(api), "PURCHASE",
            UUID.randomUUID().toString(), HEX);
        return expect(create(api, body), 200).jsonPath().getString("id");
    }

    /** The publishable key alone, as a signed-out client sends it. */
    private static RequestSpecification anon() {
        return request(SUPABASE).header("apikey", ANON).auth().oauth2(ANON);
    }

    private static void conflict(Response response) {
        expect(response, 409);
        assertEquals("PT409", response.jsonPath().getString("code"));
    }

    @Test
    void theOwnerReadsTheirProposalAndRevisionAndNobodyElseDoes() {
        Api owner = Api.newUser();
        Api other = Api.newUser();
        String id = created(owner, plan(owner));
        Response mine = expect(owner.databaseApi().get(PROPOSALS + "?id=eq." + id), 200);
        assertEquals("ACTIVE", mine.jsonPath().getString("[0].status"));
        assertEquals(owner.userId, mine.jsonPath().getString("[0].user_id"));
        assertTrue(revision(owner) > 0, "creating the plan raised the owner's revision");

        assertEquals(List.of(), expect(other.databaseApi().get(PROPOSALS + "?id=eq." + id), 200)
            .jsonPath().getList("$"));
        assertEquals(List.of(), expect(other.databaseApi()
            .get(REVISIONS + "?user_id=eq." + owner.userId), 200).jsonPath().getList("$"));
    }

    @Test
    void directWritesAreRefusedForSignedInAndAnonymousClients() {
        Api owner = Api.newUser();
        String id = created(owner, plan(owner));
        // user_id is a column of all three tables, so PostgREST forwards the
        // write and the grant, not the schema cache, refuses it.
        Map<String, Object> row = Map.of("user_id", owner.userId);
        String own = "?user_id=eq." + owner.userId;
        for (String table : List.of(PROPOSALS, REVISIONS, EVENTS)) {
            expect(owner.databaseApi().body(row).post(table), 403);
            expect(owner.databaseApi().body(row).patch(table + own), 403);
            expect(owner.databaseApi().delete(table + own), 403);
            expect(anon().body(row).post(table), 401);
            expect(anon().body(row).patch(table + own), 401);
            expect(anon().delete(table + own), 401);
        }
        assertEquals("ACTIVE", expect(owner.databaseApi().get(PROPOSALS + "?id=eq." + id), 200)
            .jsonPath().getString("[0].status"));
    }

    @Test
    void anonCannotCallTheProposalFunctions() {
        for (Response response : List.of(
                anon().body(proposal(1, 1, 0, "PURCHASE", UUID.randomUUID().toString(), HEX)).post(CREATE),
                anon().body(Map.of("p_proposal_id", UUID.randomUUID().toString())).post(CANCEL),
                anon().body(Map.of("p_proposal_id", UUID.randomUUID().toString(), "p_option_id", "APPLY",
                    "p_confirmation_message_id", 1, "p_idempotency_key", UUID.randomUUID().toString()))
                    .post("/rest/v1/rpc/confirm_budget_plan_proposal"),
                anon().body(Map.of("p_proposal_id", UUID.randomUUID().toString(), "p_option_id", "APPLY",
                    "p_confirmation_message_id", 1, "p_idempotency_key", UUID.randomUUID().toString()))
                    .post("/rest/v1/rpc/confirm_goal_plan_proposal"),
                anon().body(Map.of("p_proposal_id", UUID.randomUUID().toString(), "p_kind", "PURCHASE",
                    "p_idempotency_key", UUID.randomUUID().toString(), "p_request_fingerprint", HEX))
                    .post("/rest/v1/rpc/claim_budget_plan_proposal"))) {
            expect(response, 401);
            assertEquals("42501", response.jsonPath().getString("code"));
            // The grant, not the function body, must stop the call.
            assertTrue(response.jsonPath().getString("message").startsWith("permission denied for function"),
                () -> "Unexpected error: " + response.asString());
        }
    }

    @Test
    void aStaleVersionOrRevisionIsAConflictAndAnotherUsersPlanIsRefused() {
        Api owner = Api.newUser();
        Api other = Api.newUser();
        long planId = plan(owner);
        long current = revision(owner);
        conflict(create(owner, proposal(planId, 2, current, "PURCHASE", UUID.randomUUID().toString(), HEX)));
        conflict(create(owner, proposal(planId, 1, current + 1, "PURCHASE", UUID.randomUUID().toString(), HEX)));

        Response foreign = create(other, proposal(planId, 1, revision(other), "PURCHASE",
            UUID.randomUUID().toString(), HEX));
        expect(foreign, 403);
        assertEquals("42501", foreign.jsonPath().getString("code"));
        assertEquals(List.of(), expect(owner.databaseApi().get(PROPOSALS + "?select=id"), 200)
            .jsonPath().getList("$"));
    }

    @Test
    void aKeyNamesOneProposalAcrossBothKinds() {
        Api owner = Api.newUser();
        long planId = plan(owner);
        long current = revision(owner);
        String key = UUID.randomUUID().toString();
        String first = expect(create(owner, proposal(planId, 1, current, "PURCHASE", key, HEX)), 200)
            .jsonPath().getString("id");
        // The same request returns the stored proposal.
        assertEquals(first, expect(create(owner, proposal(planId, 1, current, "PURCHASE", key, HEX)), 200)
            .jsonPath().getString("id"));
        // Another request, of either kind, cannot reuse the key.
        conflict(create(owner, proposal(planId, 1, current, "GOAL", key, "b".repeat(64))));
        conflict(create(owner, proposal(planId, 1, current, "PURCHASE", key, "c".repeat(64))));
        expect(create(owner, withNewGoal(proposal(planId, 1, current, "GOAL",
            UUID.randomUUID().toString(), HEX))), 200);
    }

    /** A goal the confirmation would create, due a month from today. */
    private static Map<String, Object> withNewGoal(Map<String, Object> body) {
        body.put("p_goal_name", "Đà Lạt");
        body.put("p_goal_target_amount", "100000.00");
        body.put("p_goal_current_amount", "0.00");
        body.put("p_goal_target_date",
            LocalDate.now(ZoneId.of("Asia/Ho_Chi_Minh")).plusDays(30).toString());
        return body;
    }

    @Test
    void aGoalProposalCarriesItsGoalAndAPurchaseNone() {
        Api owner = Api.newUser();
        long planId = plan(owner);
        long current = revision(owner);
        Response bare = create(owner, proposal(planId, 1, current, "GOAL", UUID.randomUUID().toString(), HEX));
        expect(bare, 400);
        assertEquals("22023", bare.jsonPath().getString("code"));
        Response purchase = create(owner, withNewGoal(proposal(planId, 1, current, "PURCHASE",
            UUID.randomUUID().toString(), HEX)));
        expect(purchase, 400);
        assertEquals("22023", purchase.jsonPath().getString("code"));

        String id = expect(create(owner, withNewGoal(proposal(planId, 1, current, "GOAL",
            UUID.randomUUID().toString(), HEX))), 200).jsonPath().getString("id");
        Response stored = expect(owner.databaseApi().get(PROPOSALS + "?id=eq." + id), 200);
        assertTrue(stored.jsonPath().getBoolean("[0].goal_is_new"));
        assertEquals("Đà Lạt", stored.jsonPath().getString("[0].goal_name"));
        assertFalse(stored.jsonPath().getBoolean("[0].goal_sets_target_date"));
    }

    @Test
    void cancellingSetsCancelledAndWritesNoFinanceData() {
        Api owner = Api.newUser();
        Api other = Api.newUser();
        String id = created(owner, plan(owner));
        long before = revision(owner);

        Response foreign = other.databaseApi().body(Map.of("p_proposal_id", id)).post(CANCEL);
        expect(foreign, 403);
        assertEquals("42501", foreign.jsonPath().getString("code"));

        for (int attempt = 0; attempt < 2; attempt++) {
            assertEquals("CANCELLED", expect(owner.databaseApi().body(Map.of("p_proposal_id", id))
                .post(CANCEL), 200).jsonPath().getString("status"));
        }
        assertEquals(before, revision(owner));
        assertEquals(0, expect(owner.get(TRANSACTIONS), 200).jsonPath().getInt("total"));
    }

    @Test
    void aTransactionRaisesOnlyItsOwnersRevision() {
        Api owner = Api.newUser();
        Api other = Api.newUser();
        long wallet = owner.account("Ví", "100000");
        long ownerBefore = revision(owner);
        long otherBefore = revision(other);
        owner.transaction(Map.of("account_id", wallet, "amount", "10", "transaction_type", "expense"));
        // The exact count per statement is checked in sql/budget_plan_proposals_test.sql.
        assertTrue(revision(owner) > ownerBefore, "the owner's revision moved");
        assertEquals(otherBefore, revision(other));
    }
}
