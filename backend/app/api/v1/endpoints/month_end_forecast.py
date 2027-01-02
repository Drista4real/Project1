"""HTTP endpoint for the month-end forecast (ADR 0022)."""

from typing import Annotated

from fastapi import APIRouter, Depends

from app.api.dependencies import UserDependency
from app.application.month_end_forecast import MonthEndForecastService
from app.domain.budget_plan import local_today
from app.domain.month_end_forecast import MonthEndForecast
from app.infrastructure.repositories.month_end_forecast import (
    SupabaseMonthEndForecastSource,
)

router = APIRouter(prefix="/api/v1", tags=["Month-end forecast"])


def get_month_end_forecast_service(context: UserDependency) -> MonthEndForecastService:
    """Build the forecast service for the authenticated owner."""
    return MonthEndForecastService(
        SupabaseMonthEndForecastSource(context.client, context.user_id)
    )


ForecastService = Annotated[
    MonthEndForecastService, Depends(get_month_end_forecast_service)
]


@router.get("/month-end-forecast", response_model=MonthEndForecast)
def month_end_forecast(service: ForecastService) -> MonthEndForecast:
    """Forecast the current Vietnam month with a formula, never a model."""
    return service.load(local_today())
