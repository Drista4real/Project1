package vn.kakeibo.e2e;

import io.restassured.response.Response;
import java.time.LocalDate;
import java.time.ZoneId;
import java.util.Map;
import org.junit.jupiter.api.Test;
import vn.kakeibo.e2e.support.Api;
import static org.junit.jupiter.api.Assertions.*;
import static vn.kakeibo.e2e.support.Api.*;

/** The month-end forecast reads the owner's real rows (ADR 0022). */
class MonthEndForecastIT {
    private static final String FORECAST = "/api/v1/month-end-forecast";
    private static final LocalDate TODAY = LocalDate.now(ZoneId.of("Asia/Ho_Chi_Minh"));

    /** Noon in Vietnam, so the day is the same in every time zone used here. */
    private static String noon(LocalDate day) {
        return day + "T12:00:00+07:00";
    }

    @Test
    void fixedExpensesAndTransfersAreNotFlexibleSpending() {
        Api owner = Api.newUser();
        long cash = owner.account("Tiền mặt", "5000000");
        long bank = owner.account("Ngân hàng", "0");
        LocalDate past = TODAY.minusDays(10);
        owner.create("recurring_transactions", Map.of(
            "amount", "1500000", "transaction_type", "expense",
            "description", "Tiền trọ", "frequency", "monthly",
            "start_date", past.toString(), "next_execution_date", past.toString()));
        owner.transaction(Map.of("account_id", cash, "amount", "1500000",
            "transaction_type", "expense", "clean_description", "Tiền trọ",
            "transaction_date", noon(past)));
        owner.transaction(Map.of("account_id", cash, "amount", "100000",
            "transaction_type", "expense", "clean_description", "Ăn phở",
            "transaction_date", noon(past)));
        owner.transaction(Map.of("account_id", cash, "to_account_id", bank,
            "amount", "700000", "transaction_type", "transfer",
            "transaction_date", noon(past)));

        Response forecast = expect(owner.get(FORECAST), 200);

        money(forecast, "inputs.total_balance", "3400000");
        money(forecast, "inputs.average_daily_flexible_spending", "10000");
        assertEquals(10, forecast.jsonPath().getInt("inputs.days_with_data"));
        assertTrue(forecast.jsonPath().getBoolean("is_estimate"));
    }

    @Test
    void aWeeklyItemStartedTodayOwesOnlyItsLaterDates() {
        Api owner = Api.newUser();
        long cash = owner.account("Tiền mặt", "5000000");
        owner.create("recurring_transactions", Map.of(
            "amount", "200000", "transaction_type", "expense",
            "description", "Học phí", "frequency", "weekly",
            "start_date", TODAY.toString(), "next_execution_date", TODAY.toString()));
        owner.transaction(Map.of("account_id", cash, "amount", "200000",
            "transaction_type", "expense", "clean_description", "Học phí",
            "transaction_date", noon(TODAY)));

        int laterDates = (TODAY.lengthOfMonth() - TODAY.getDayOfMonth()) / 7;
        money(expect(owner.get(FORECAST), 200), "inputs.unpaid_fixed_expenses",
            String.valueOf(200000 * laterDates));
    }

    @Test
    void anotherUsersDataNeverEntersTheForecast() {
        Api owner = Api.newUser();
        owner.account("Ví", "5000000");

        Response forecast = expect(Api.newUser().get(FORECAST), 200);

        money(forecast, "inputs.total_balance", "0");
        assertEquals(0, forecast.jsonPath().getInt("inputs.days_with_data"));
    }

    @Test
    void theForecastNeedsASession() {
        expect(request(BASE).get(FORECAST), 401);
    }
}
