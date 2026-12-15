"""Validator rejections in domain.management and pagination fallbacks in the
Supabase transaction repository (TV2 B5 follow-up)."""

from datetime import date
from decimal import Decimal
from unittest.mock import MagicMock

import pytest
from postgrest.exceptions import APIError
from pydantic import ValidationError

from app.domain.management import (
    AccountCreateInput,
    BudgetInput,
    CategoryInput,
    DebtInput,
    ForecastInput,
    RecurringInput,
)
from app.infrastructure.repositories.transactions import (
    SupabaseTransactionRepository,
)

REQUEST_ID = "a" * 32


def test_initial_income_requires_client_request_id():
    with pytest.raises(ValidationError, match="mã yêu cầu"):
        AccountCreateInput(
            name="Ví", account_type="cash", balance=Decimal(10),
            record_initial_income=True,
        )


def test_initial_income_rejects_zero_balance_and_archived():
    for extra in ({"balance": Decimal(0)}, {"is_archived": True}):
        data = {"name": "Ví", "account_type": "cash", "balance": Decimal(10),
                "record_initial_income": True, "client_request_id": REQUEST_ID}
        data.update(extra)
        with pytest.raises(ValidationError, match="Thu nhập ban đầu"):
            AccountCreateInput(**data)


def test_initial_income_accepts_valid_request():
    item = AccountCreateInput(
        name="Ví", account_type="cash", balance=Decimal(10),
        record_initial_income=True, client_request_id=REQUEST_ID,
    )
    assert item.client_request_id == REQUEST_ID


def test_category_pillar_must_match_income_flag():
    with pytest.raises(ValidationError, match="Trụ cột"):
        CategoryInput(name="Lương", is_income=True, pillar="needs")
    with pytest.raises(ValidationError, match="Trụ cột"):
        CategoryInput(name="Ăn", is_income=False, pillar="income")
    assert CategoryInput(name="Ăn", pillar="needs").pillar == "needs"


def test_budget_requires_first_day_and_single_target():
    with pytest.raises(ValidationError, match="đầu tháng"):
        BudgetInput(month_year=date(2026, 12, 2), limit_amount=Decimal(1))
    with pytest.raises(ValidationError, match="danh mục hoặc trụ cột"):
        BudgetInput(month_year=date(2026, 12, 1), limit_amount=Decimal(1),
                    category_id=1, pillar="needs")
    assert BudgetInput(month_year=date(2026, 12, 1), limit_amount=Decimal(1))


def test_debt_paid_amount_cannot_exceed_amount():
    with pytest.raises(ValidationError, match="vượt quá"):
        DebtInput(type="debt", person_name="A", amount=Decimal(5),
                  paid_amount=Decimal(6))
    assert DebtInput(type="loan", person_name="A", amount=Decimal(5),
                     paid_amount=Decimal(5))


def _recurring(**over):
    base = dict(amount=Decimal(1), transaction_type="expense", description="x",
                frequency="monthly", start_date=date(2026, 1, 10),
                next_execution_date=date(2026, 1, 10))
    base.update(over)
    return RecurringInput(**base)


def test_recurring_date_order():
    with pytest.raises(ValidationError, match="từ ngày bắt đầu"):
        _recurring(next_execution_date=date(2026, 1, 9))
    with pytest.raises(ValidationError, match="Ngày kết thúc"):
        _recurring(end_date=date(2026, 1, 9))
    assert _recurring(end_date=date(2026, 1, 10)).end_date == date(2026, 1, 10)


def test_forecast_bounds_order():
    base = dict(forecast_date=date(2026, 1, 1), predicted_balance=Decimal(0))
    with pytest.raises(ValidationError, match="Cận dưới"):
        ForecastInput(**base, lower_bound=Decimal(5), upper_bound=Decimal(1))
    assert ForecastInput(**base, lower_bound=Decimal(1), upper_bound=Decimal(5))
    assert ForecastInput(**base, lower_bound=Decimal(1))  # one bound only



def _repo(execute_effects):
    client = MagicMock()
    builder = MagicMock()
    for name in ("select", "eq", "order", "range"):
        getattr(builder, name).return_value = builder
    builder.execute.side_effect = execute_effects
    client.table.return_value = builder
    return SupabaseTransactionRepository(client, "u1"), builder


def _result(data=None, count=0):
    r = MagicMock()
    r.data = data or []
    r.count = count
    return r


def test_list_filters_by_kind():
    repo, builder = _repo([_result([{"id": 1}], 1)])
    out = repo.list(10, 0, "expense")
    builder.eq.assert_any_call("transaction_type", "expense")
    assert out["items"] == [{"id": 1}] and out["total"] == 1


@pytest.mark.parametrize("kind", [None, "income"])
def test_list_past_end_recounts(kind):
    error = APIError({"code": "PGRST103", "message": "range"})
    repo, builder = _repo([error, _result(count=7)])
    out = repo.list(10, 50, kind)
    assert out == {"items": [], "total": 7, "limit": 10, "offset": 50}
    typed = [c for c in builder.eq.call_args_list
             if c.args[0] == "transaction_type"]
    assert len(typed) == (2 if kind else 0)


def test_list_other_api_error_is_reraised():
    error = APIError({"code": "XX000", "message": "boom"})
    repo, _ = _repo([error])
    with pytest.raises(APIError):
        repo.list(10, 20, None)
