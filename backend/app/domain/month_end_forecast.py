"""Month-end forecast: a fixed formula over recorded data (ADR 0022).

No language model and no trained model takes part. Every figure is a
``Decimal`` and the functions read no clock and no database.
"""

from decimal import ROUND_DOWN, Decimal
from typing import Annotated

from pydantic import AfterValidator, BaseModel, ConfigDict, Field

from app.domain.budget_models import MONEY_QUANTUM, quantize_money

#: Flexible spending is averaged over at most this many full days.
FLEXIBLE_WINDOW_DAYS = 30

#: A forecast read from fewer days of data than this is only an estimate.
MIN_RELIABLE_DAYS = 14

#: An amount to the cent, so every figure has one format on the wire.
Money = Annotated[Decimal, AfterValidator(quantize_money)]


class MonthEndForecastInputs(BaseModel):
    """The figures a forecast is computed from, shown to the user as they are."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    total_balance: Money
    expected_income: Money = Field(ge=0)
    unpaid_fixed_expenses: Money = Field(ge=0)
    average_daily_flexible_spending: Money = Field(ge=0)
    savings_target: Money = Field(ge=0)
    #: Today counts, so the last day of a month still has one day left.
    days_left: int = Field(ge=1)
    days_with_data: int = Field(ge=0)


class MonthEndForecast(BaseModel):
    """What is left at the end of the month and what a day may cost."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    month_end_balance: Decimal
    daily_spendable: Decimal
    is_estimate: bool
    is_negative: bool
    inputs: MonthEndForecastInputs


def average_daily_spending(total: Decimal, days_with_data: int) -> Decimal:
    """Spread ``total`` over the days that have data; no data gives zero."""
    if days_with_data <= 0:
        return Decimal("0.00")
    return quantize_money(total / days_with_data)


def forecast_month_end(inputs: MonthEndForecastInputs) -> MonthEndForecast:
    """Apply the two formulas of ADR 0022.

    ``daily_spendable`` is rounded down, so spending it every day never
    exceeds the money there is, and it is zero when nothing may be spent.
    """
    committed = (
        inputs.total_balance + inputs.expected_income - inputs.unpaid_fixed_expenses
    )
    month_end = quantize_money(
        committed - inputs.average_daily_flexible_spending * inputs.days_left
    )
    spendable = max(committed - inputs.savings_target, Decimal(0))
    return MonthEndForecast(
        month_end_balance=month_end,
        daily_spendable=(spendable / inputs.days_left).quantize(
            MONEY_QUANTUM, rounding=ROUND_DOWN
        ),
        is_estimate=inputs.days_with_data < MIN_RELIABLE_DAYS,
        is_negative=month_end < 0,
        inputs=inputs,
    )
