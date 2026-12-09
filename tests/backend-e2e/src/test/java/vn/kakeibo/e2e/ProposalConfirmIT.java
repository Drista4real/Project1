package vn.kakeibo.e2e;

import io.restassured.response.Response;
import java.nio.charset.StandardCharsets;
import java.security.MessageDigest;
import java.time.LocalDate;
import java.time.ZoneId;
import java.util.HashMap;
import java.util.HexFormat;
import java.util.List;
import java.util.Map;
import java.util.UUID;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.params.ParameterizedTest;
import org.junit.jupiter.params.provider.ValueSource;
import vn.kakeibo.e2e.support.Api;
import static org.junit.jupiter.api.Assertions.*;
import static vn.kakeibo.e2e.support.Api.*;

/**
 * Confirming a stored proposal (ADR 0013, 0015) straight through PostgREST.
 * Every case is the README example (section 3): day 5 of a 30-day plan with
 * 3,000,000 to spend, 400,000 already spent, a purchase of 1,500,000. Its cut
 * is pinned to the Python engine in TestTheDatabaseCutMatchesTheEngine, so a
 * proposal stored with these options is one the database accepts, and a
 * refusal comes from the case, not from forged figures.
 */
class ProposalConfirmIT {
    private static final String PLANS = "/api/v1/budget-plans";
    private static final String CREATE = "/rest/v1/rpc/create_budget_plan_proposal";
    private static final String CANCEL = "/rest/v1/rpc/cancel_budget_plan_proposal";
    private static final String CONFIRM = "/rest/v1/rpc/confirm_budget_plan_proposal";
    private static final String PROPOSALS = "/rest/v1/budget_plan_proposals";
    private static final String REVISIONS = "/rest/v1/finance_revisions";
    private static final String ROWS = "/rest/v1/transactions";
    private static final String EVENTS = "/rest/v1/budget_plan_events";
    private static final ZoneId VIETNAM = ZoneId.of("Asia/Ho_Chi_Minh");
    private static final String PRICE = "1500000.00";
    /** The engine's cut for PRICE: food, transport, allowance after, unallocated. */
    private static final List<String> CUT = List.of("33846.15", "8461.54", "42307.69", "0.06");
    /** The engine's cut for a price of 1,000,000 on the same day. */
    private static final List<String> CHEAPER_CUT = List.of("49230.77", "12307.69", "61538.46", "0.04");

    private record Owner(Api api, long plan, long wallet, long expense, long category) {}

    private static LocalDate today() {
        return LocalDate.now(VIETNAM);
    }

    /** A user on day 5 of the example plan, with a needs category of their own. */
    private static Owner owner() {
        // A case previews and confirms on one Vietnam day. It makes fewer than
        // 40 requests, each bounded by Api's 10 s connect and 20 s read
        // timeouts, so it starts only with 20 minutes of the day left.
        java.time.LocalTime now = java.time.LocalTime.now(VIETNAM);
        if (now.isAfter(java.time.LocalTime.of(23, 40))) {
            try {
                Thread.sleep(java.time.Duration.between(now, java.time.LocalTime.MAX).toMillis() + 2000);
            } catch (InterruptedException e) {
                Thread.currentThread().interrupt();
                throw new IllegalStateException(e);
            }
        }
        Api api = Api.newUser();
        long wallet = api.account("Ví", "5000000");
        LocalDate start = today().minusDays(4);
        Map<String, Object> plan = new HashMap<>();
        plan.put("total_income", "8000000.00");
        plan.put("fixed_expenses", "3000000.00");
        plan.put("savings_target", "2000000.00");
        plan.put("duration_days", 30);
        plan.put("survival_floor_override", "10000.00");
        plan.put("start_date", start.toString());
        long planId = expect(api.post(PLANS, plan), 201).jsonPath().getLong("plan.id");
        long expense = api.transaction(Map.of("account_id", wallet, "amount", "400000.00",
            "transaction_type", "expense",
            "transaction_date", start.plusDays(1).atTime(12, 0).atZone(VIETNAM).toOffsetDateTime().toString()));
        long category = api.create("categories", Map.of("name", "Thiết yếu", "pillar", "needs"));
        return new Owner(api, planId, wallet, expense, category);
    }

    private static long revision(Api api) {
        return expect(api.databaseApi().get(REVISIONS + "?select=revision"), 200)
            .jsonPath().getLong("[0].revision");
    }

    private static List<Map<String, Object>> options(List<String> cut) {
        return List.of(
            Map.of("option_id", "APPLY", "action", "APPLY", "label", "Đã mua",
                "floor_acknowledgement_required", false,
                "allocations", List.of(
                    Map.of("group_key", "food", "pillar", "needs", "daily_amount", cut.get(0)),
                    Map.of("group_key", "lifestyle", "pillar", "wants", "daily_amount", "0.00"),
                    Map.of("group_key", "transport", "pillar", "needs", "daily_amount", cut.get(1))),
                "daily_allowance_after", cut.get(2),
                "unallocated_amount", cut.get(3)),
            Map.of("option_id", "CANCEL", "action", "CANCEL", "label", "Hoãn lại",
                "floor_acknowledgement_required", false, "allocations", List.of()));
    }

    /** Stores a purchase proposal at the owner's current revision, as the chat tool does. */
    private static String propose(Owner owner, String price, List<String> cut, long wallet, Long category) {
        Map<String, Object> body = new HashMap<>();
        body.put("p_kind", "PURCHASE");
        body.put("p_plan_id", owner.plan());
        body.put("p_plan_version", 1);
        body.put("p_source_revision", revision(owner.api()));
        body.put("p_local_date", today().toString());
        body.put("p_amount", price);
        body.put("p_options", options(cut));
        body.put("p_digest", "a".repeat(64));
        body.put("p_algorithm_version", "rebalance-proposal-v1");
        body.put("p_floor_acknowledgement_required", false);
        body.put("p_idempotency_key", UUID.randomUUID().toString());
        body.put("p_request_fingerprint", UUID.randomUUID().toString().replace("-", "").repeat(2));
        body.put("p_account_id", wallet);
        body.put("p_category_id", category);
        body.put("p_group_key", "lifestyle");
        body.put("p_description", "Tai nghe");
        return expect(owner.api().databaseApi().body(body).post(CREATE), 200).jsonPath().getString("id");
    }

    private static String propose(Owner owner) {
        return propose(owner, PRICE, CUT, owner.wallet(), null);
    }

    /** The user message the client sends when the apply chip is tapped. */
    private static long tap(Api api, String proposal) {
        long session = api.create("ai_chat_sessions", Map.of("title", "Mua sắm"));
        return api.create("ai_chat_messages", Map.of("session_id", session, "sender", "user",
            "content", "Trả lời:\n1. Đã mua (mã đề xuất " + proposal + "/APPLY)"));
    }

    private static Response confirm(Api api, String proposal, String option, long message, String key) {
        return api.databaseApi().body(Map.of("p_proposal_id", proposal, "p_option_id", option,
            "p_confirmation_message_id", message, "p_idempotency_key", key)).post(CONFIRM);
    }

    private static Response confirm(Api api, String proposal) {
        return confirm(api, proposal, "APPLY", tap(api, proposal), UUID.randomUUID().toString());
    }

    private static Response conflict(Response response) {
        expect(response, 409);
        assertEquals("PT409", response.jsonPath().getString("code"), response::asString);
        return response;
    }

    private static String status(Api api, String proposal) {
        return expect(api.databaseApi().get(PROPOSALS + "?id=eq." + proposal + "&select=status"), 200)
            .jsonPath().getString("[0].status");
    }

    private static List<Map<String, Object>> purchases(Api api) {
        return expect(api.databaseApi().get(ROWS + "?amount=eq." + PRICE
            + "&select=id,amount,account_id,category_id,raw_description"), 200).jsonPath().getList("$");
    }

    private static Map<String, Object> plan(Owner owner) {
        return expect(owner.api().get(PLANS + "/" + owner.plan()), 200).jsonPath().getMap("plan");
    }

    @Test
    void anotherPriceOrCategoryLeavesTheOldProposalActiveAndTheFirstAppliedWins() {
        // ADR 0013, Known limits: a new preview does not replace the old one;
        // the one applied first makes every other proposal stale.
        Owner owner = owner();
        Api api = owner.api();
        String old = propose(owner);
        String cheaper = propose(owner, "1000000.00", CHEAPER_CUT, owner.wallet(), null);
        String recategorised = propose(owner, PRICE, CUT, owner.wallet(), owner.category());
        for (String id : List.of(old, cheaper, recategorised)) {
            assertEquals("ACTIVE", status(api, id));
        }

        Response receipt = expect(confirm(api, old), 200);
        long transaction = receipt.jsonPath().getLong("transaction_id");
        // The old proposal applies its own stored terms, not the newer ones:
        // its cut, in the receipt and in the plan, and its purchase.
        money(receipt, "daily_allowance_after", CUT.get(2));
        money(receipt, "after.food", CUT.get(0));
        money(receipt, "after.transport", CUT.get(1));
        money(expect(api.get(PLANS + "/" + owner.plan()), 200), "plan.daily_allowance", CUT.get(2));
        Response today = expect(api.databaseApi().get("/rest/v1/daily_allocations?plan_id=eq." + owner.plan()
            + "&alloc_date=eq." + today() + "&group_key=eq.food&select=amount"), 200);
        money(today, "[0].amount", CUT.get(0));
        List<Map<String, Object>> written = purchases(api);
        assertEquals(1, written.size());
        assertEquals(transaction, ((Number) written.get(0).get("id")).longValue());
        assertEquals(owner.wallet(), ((Number) written.get(0).get("account_id")).longValue());
        assertNull(written.get(0).get("category_id"));
        assertEquals("Tai nghe", written.get(0).get("raw_description"));

        conflict(confirm(api, cheaper));
        conflict(confirm(api, recategorised));
        assertEquals("APPLIED", status(api, old));
        assertEquals("ACTIVE", status(api, cheaper));
        assertEquals("ACTIVE", status(api, recategorised));
        assertEquals(1, purchases(api).size());
        assertEquals(0, expect(api.databaseApi().get(ROWS + "?amount=eq.1000000.00&select=id"), 200)
            .jsonPath().getList("$").size());
    }

    @Test
    void anotherWalletOrACancelVoidsTheOldProposal() {
        Owner owner = owner();
        Api api = owner.api();
        long bank = api.account("Ngân hàng", "5000000");
        String cancelled = propose(owner);
        assertEquals("CANCELLED", expect(api.databaseApi().body(Map.of("p_proposal_id", cancelled))
            .post(CANCEL), 200).jsonPath().getString("status"));
        String replaced = propose(owner);
        String switched = propose(owner, PRICE, CUT, bank, null);
        assertEquals("CANCELLED", status(api, replaced), "a new wallet voids the old proposal");

        conflict(confirm(api, cancelled));
        conflict(confirm(api, replaced));
        assertEquals(List.of(), purchases(api));
        // The same terms on the new wallet still apply: the refusals above
        // come from the cancel and the wallet change, not from the figures.
        expect(confirm(api, switched), 200);
        List<Map<String, Object>> written = purchases(api);
        assertEquals(1, written.size());
        assertEquals(bank, ((Number) written.get(0).get("account_id")).longValue());
    }

    @Test
    void aRetryWithTheSameKeyReturnsTheReceiptAndAnotherRequestIsRefused() {
        Owner owner = owner();
        Api api = owner.api();
        String proposal = propose(owner);
        String key = UUID.randomUUID().toString();
        long message = tap(api, proposal);
        String receipt = expect(confirm(api, proposal, "APPLY", message, key), 200).asString();

        // The response was lost: the client sends the same request again, or
        // the user taps the chip again in a new message.
        assertEquals(receipt, expect(confirm(api, proposal, "APPLY", message, key), 200).asString());
        assertEquals(receipt, expect(confirm(api, proposal, "APPLY", tap(api, proposal), key), 200).asString());
        // The same key for another request is refused, and so is the applied
        // proposal under another key.
        conflict(confirm(api, proposal, "APPLY_BELOW_FLOOR", message, key));
        conflict(confirm(api, proposal));

        assertEquals(1, purchases(api).size());
        assertEquals(1, expect(api.databaseApi().get(EVENTS + "?select=id"), 200)
            .jsonPath().getList("$").size());
        assertEquals(2, ((Number) plan(owner).get("plan_version")).intValue());
    }

    @Test
    void aForgedEventIsRefusedAndTheConfirmWritesItsOwnReceipt() throws Exception {
        // B18: an event under the key and fingerprint a confirm would look up
        // would be replayed as its receipt, so a client must not write one.
        Owner owner = owner();
        Api api = owner.api();
        String proposal = propose(owner);
        String key = UUID.randomUUID().toString();
        String fingerprint = HexFormat.of().formatHex(MessageDigest.getInstance("SHA-256")
            .digest(("PURCHASE|" + proposal + "|APPLY").getBytes(StandardCharsets.UTF_8)));
        Map<String, Object> forged = new HashMap<>();
        forged.put("plan_id", owner.plan());
        forged.put("user_id", api.userId);
        forged.put("event_type", "PURCHASE_CONFIRMED");
        forged.put("proposal", List.of());
        forged.put("accepted", List.of());
        forged.put("idempotency_key", key);
        forged.put("request_fingerprint", fingerprint);
        forged.put("result", Map.of("forged", true, "transaction_id", 1));
        Response refused = expect(api.databaseApi().body(forged).post(EVENTS), 403);
        assertEquals("42501", refused.jsonPath().getString("code"));
        assertEquals(List.of(), expect(api.databaseApi().get(EVENTS + "?select=id"), 200).jsonPath().getList("$"));

        Response receipt = expect(confirm(api, proposal, "APPLY", tap(api, proposal), key), 200);
        assertNull(receipt.jsonPath().get("forged"), receipt::asString);
        assertEquals(((Number) purchases(api).get(0).get("id")).longValue(),
            receipt.jsonPath().getLong("transaction_id"));
        assertEquals(List.of(fingerprint), expect(api.databaseApi()
            .get(EVENTS + "?select=request_fingerprint"), 200).jsonPath().getList("request_fingerprint"));
    }

    @ParameterizedTest
    @ValueSource(strings = {"transaction", "category", "envelope"})
    void aWriteElsewhereSincePreviewIsAConflictThatChangesNothing(String edit) {
        Owner owner = owner();
        Api api = owner.api();
        String proposal = propose(owner);
        long seen = revision(api);
        Map<String, Object> before = plan(owner);

        switch (edit) {
            case "transaction" -> expect(api.patch(TRANSACTIONS + "/" + owner.expense(),
                Map.of("clean_description", "Sửa ở nơi khác")), 200);
            case "category" -> expect(api.patch(MANAGE + "categories/" + owner.category(),
                Map.of("name", "Thiết yếu đã sửa")), 200);
            case "envelope" -> api.create("budgets", Map.of("category_id", owner.category(),
                "month_year", today().minusDays(4).withDayOfMonth(1).toString(), "limit_amount", "1000.00"));
            default -> fail(edit);
        }
        assertTrue(revision(api) > seen, "the edit raised the revision");

        Response refused = conflict(confirm(api, proposal));
        assertTrue(refused.jsonPath().getString("message").startsWith("Dữ liệu tài chính đã thay đổi"),
            refused::asString);
        // Nothing moved forward on its own: no purchase, the same plan, and the
        // proposal kept as it was previewed, not rebased on the new revision.
        assertEquals(List.of(), purchases(api));
        assertEquals(before, plan(owner));
        Map<String, Object> stored = expect(api.databaseApi().get(PROPOSALS + "?id=eq." + proposal
            + "&select=status,source_revision"), 200).jsonPath().getMap("[0]");
        assertEquals("ACTIVE", stored.get("status"));
        assertEquals(seen, ((Number) stored.get("source_revision")).longValue());

        // Previewing again at the new revision applies: the edit, not the
        // figures, caused the conflict.
        expect(confirm(api, propose(owner)), 200);
        assertEquals(1, purchases(api).size());
    }

    @Test
    void aPurchaseNoCutCanAbsorbIsRecordedOnItsOwnAndTheWarningStays() {
        // README section 6: with no feasible rebalance a purchase already made
        // is recorded through the plain transaction path. 2,700,000 exceeds
        // R = 2,600,000, so propose_rebalance answers INFEASIBLE and stores
        // nothing (pinned by the unit tests); the plan must not move either.
        Owner owner = owner();
        Api api = owner.api();
        String allocations = "/rest/v1/daily_allocations?plan_id=eq." + owner.plan() + "&order=id";
        String events = EVENTS + "?plan_id=eq." + owner.plan() + "&order=id";
        Map<String, Object> plan = plan(owner);
        String allocationRows = expect(api.databaseApi().get(allocations), 200).asString();
        String eventRows = expect(api.databaseApi().get(events), 200).asString();
        String proposalRows = expect(api.databaseApi().get(PROPOSALS + "?order=id"), 200).asString();

        long recorded = api.transaction(Map.of("account_id", owner.wallet(), "amount", "2700000.00",
            "transaction_type", "expense", "raw_description", "Tai nghe",
            "transaction_date", java.time.ZonedDateTime.now(VIETNAM).minusMinutes(1)
                .toOffsetDateTime().toString()));

        money(expect(api.get(TRANSACTIONS + "/" + recorded), 200), "amount", "2700000.00");
        assertEquals(plan, plan(owner));
        assertEquals(allocationRows, expect(api.databaseApi().get(allocations), 200).asString());
        assertEquals(eventRows, expect(api.databaseApi().get(events), 200).asString());
        assertEquals(proposalRows, expect(api.databaseApi().get(PROPOSALS + "?order=id"), 200).asString());

        // The warning stays: R = 3,000,000 - 400,000 - 2,700,000 is kept
        // negative, and the next purchase is below the floor.
        Response impact = expect(api.post(PLANS + "/" + owner.plan() + "/purchase-impact",
            Map.of("plan_id", owner.plan(), "current_day", 5, "amount", "100000.00")), 200);
        assertEquals("CRITICAL_DANGER", impact.jsonPath().getString("level"), impact::asString);
        assertEquals("BELOW_FLOOR", impact.jsonPath().getString("risk_level"));
        money(impact, "remaining_balance", "-100000.00");
        money(impact, "daily_allowance_after", "-7692.31");
    }
}
