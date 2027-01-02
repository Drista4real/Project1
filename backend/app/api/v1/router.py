from fastapi import APIRouter

from app.api.v1.endpoints import (
    budget_plans,
    chat,
    community,
    finance,
    health,
    linked_bank_accounts,
    management,
    month_end_forecast,
    sepay,
    transactions,
)
from app.api.v1.ingestion import router as ingestion_router

api_router = APIRouter()
api_router.include_router(health.router)
api_router.include_router(transactions.router)
api_router.include_router(finance.router)
api_router.include_router(management.router)
api_router.include_router(month_end_forecast.router)
api_router.include_router(ingestion_router)
api_router.include_router(budget_plans.router)
api_router.include_router(community.router)
api_router.include_router(chat.router)
api_router.include_router(sepay.router)
api_router.include_router(linked_bank_accounts.router)
