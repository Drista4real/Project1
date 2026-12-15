"""Run API44–55 against an in-memory FastAPI stack via Newman.

Each collection gets a fresh stack on a loopback port. Routing, validation,
the ingestion routes and the budget services are the real application code.
Supabase Auth, the plan store and the AI providers are replaced by local
doubles, so no request leaves the machine and no shared data is touched.
"""

import argparse
import io
import os
import shutil
import socket
import subprocess
import sys
import threading
import time
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import date, timedelta
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace
from typing import Annotated, Any
from unittest.mock import AsyncMock

ROOT = Path(__file__).resolve().parent
BACKEND = ROOT.parents[2] / "backend"
REPORT = ROOT / "newman"
APIS = range(44, 56)

# Settings are cached when app.main is imported; no route here needs LoRA.
if __name__ == "__main__":
    os.environ["CLASSIFIER_WARMUP"] = "false"
sys.path.insert(0, str(BACKEND))

import uvicorn  # noqa: E402
from fastapi import Depends, HTTPException  # noqa: E402
from fastapi.security import HTTPAuthorizationCredentials  # noqa: E402
from PIL import Image  # noqa: E402

from app.api.dependencies import UserContext, bearer, get_user_context  # noqa: E402
from app.api.v1.endpoints.budget_plans import (  # noqa: E402
    get_budget_plan_service,
    get_purchase_impact_service,
    get_setup_defaults_service,
)
from app.application.budget_plan import (  # noqa: E402
    BudgetPlanService,
    PurchaseImpactService,
    SetupDefaultsService,
)
from app.domain.budget_plan import (  # noqa: E402
    OPEN_PLAN_STATUSES,
    BudgetPlan,
    BudgetPlanCreateInput,
    DailyAllocation,
    EnvelopeCapacity,
    GroupRatios,
    PlanEvent,
    compute_plan_totals,
    is_plan_expired,
    local_today,
    plan_end_date,
)
from app.domain.interfaces.classifier_interface import (  # noqa: E402
    ClassificationResult,
)
from app.domain.interfaces.vlm_interface import ReceiptData  # noqa: E402
from app.domain.transactions import TransactionError  # noqa: E402
from app.infrastructure.ai import transaction_parser  # noqa: E402
from app.infrastructure.ai.cloud_vlm import _gemini  # noqa: E402
from app.infrastructure.ai.cloud_vlm._common import CloudVLMError  # noqa: E402
from app.main import app  # noqa: E402

#: Local test tokens accepted only by this harness. They are not secrets.
TOKENS = {"tv2-owner-token": "tv2-owner", "tv2-other-token": "tv2-other"}

#: Each receipt fixture's width selects what the primary and backup readers do.
QWEN_READS, QWEN_FAILS, BOTH_FAIL = 10, 11, 12

#: A PCM body made of this byte makes the audio provider time out.
AUDIO_TIMEOUT_BYTE = b"B"

#: Every plan in the store spends this much per elapsed day before today.
SPENT_PER_DAY = Decimal("700000")


def provider_calls() -> dict[str, int]:
    """Return fresh counters for the provider calls of one collection."""
    return {"audio": 0, "receipt_primary": 0, "receipt_backup": 0}


CALLS = provider_calls()


def build_plan(plan_id: int, data: BudgetPlanCreateInput, status: str) -> BudgetPlan:
    """Build a stored plan from the engine's own totals."""
    totals = compute_plan_totals(
        total_income=data.total_income,
        fixed_expenses=data.fixed_expenses,
        savings_target=data.savings_target,
        duration_days=data.duration_days,
        group_ratios=data.group_ratios,
        survival_floor_override=data.survival_floor_override,
    )
    return BudgetPlan(
        id=plan_id,
        title=data.title,
        status=status,
        total_income=data.total_income,
        duration_days=data.duration_days,
        savings_target=data.savings_target,
        fixed_expenses=data.fixed_expenses,
        start_date=data.start_date,
        spendable_budget=totals.spendable_budget,
        daily_allowance=totals.daily_allowance,
        survival_floor=totals.survival_floor,
        plan_version=1,
        config_version="budget-engine-v1",
        groups=totals.groups,
        idempotency_key=data.idempotency_key,
    )


def seed_input(start: date, title: str) -> BudgetPlanCreateInput:
    """Return the setup answers shared by the seeded plans."""
    return BudgetPlanCreateInput(
        title=title,
        total_income=Decimal("8000000.00"),
        duration_days=7,
        savings_target=Decimal("1000000.00"),
        fixed_expenses=Decimal("1400000.00"),
        group_ratios=GroupRatios(),
        start_date=start,
    )


class PlanStore:
    """One owner's plans, allocations and events, kept in memory."""

    def __init__(self, plans: list[BudgetPlan], next_id: int) -> None:
        """Index the seeded plans and record one creation event for each."""
        self.plans = {plan.id: plan for plan in plans}
        self.events: dict[int, list[PlanEvent]] = {}
        self.next_id = next_id
        for plan in plans:
            self._record(plan)

    def _record(self, plan: BudgetPlan) -> None:
        """Append the creation event of a plan."""
        self.events.setdefault(plan.id, []).append(
            PlanEvent(
                id=len(self.events) + 1,
                plan_id=plan.id,
                event_type="CREATED",
                after_state={"status": plan.status, "plan_version": 1},
            )
        )

    def create(self, data: BudgetPlanCreateInput) -> BudgetPlan:
        """Store a new plan; a repeated idempotency key returns the first one."""
        for plan in self.plans.values():
            if data.idempotency_key and plan.idempotency_key == data.idempotency_key:
                return plan
        plan = build_plan(self.next_id, data, "ACTIVE")
        self.plans[plan.id] = plan
        self.next_id += 1
        self._record(plan)
        return plan

    def get(self, plan_id: int) -> BudgetPlan:
        """Return a plan of this owner or refuse with 404."""
        if plan_id not in self.plans:
            raise TransactionError(404, "Không tìm thấy kế hoạch.")
        return self.plans[plan_id]

    def expire_overdue(self) -> int:
        """Expire the open plans whose last day has passed."""
        today = local_today()
        overdue = [
            plan
            for plan in self.plans.values()
            if plan.status in OPEN_PLAN_STATUSES and is_plan_expired(plan, today)
        ]
        for plan in overdue:
            self.plans[plan.id] = plan.model_copy(update={"status": "EXPIRED"})
        return len(overdue)

    def list_plans(self, active_only: bool, limit: int, offset: int) -> dict:
        """Page through the plans, newest id first, like the real repository."""
        if active_only:
            self.expire_overdue()
        items = sorted(
            (
                plan
                for plan in self.plans.values()
                if not active_only or plan.status in OPEN_PLAN_STATUSES
            ),
            key=lambda plan: plan.id,
            reverse=True,
        )
        return {
            "items": items[offset : offset + limit],
            "total": len(items),
            "limit": limit,
            "offset": offset,
        }

    def allocations(self, plan_id: int) -> list[DailyAllocation]:
        """Project every group of the plan onto each of its days."""
        plan = self.get(plan_id)
        return [
            DailyAllocation(
                day_index=day + 1,
                alloc_date=plan.start_date + timedelta(days=day),
                group_key=group.group_key,
                pillar=group.pillar,
                amount=group.daily_amount,
            )
            for day in range(plan.duration_days)
            for group in plan.groups
        ]

    def groups_on(self, plan_id: int, day: date) -> tuple:
        """Return the plan's groups on a day inside its window."""
        plan = self.get(plan_id)
        inside = (
            plan.start_date <= day <= plan_end_date(plan.start_date, plan.duration_days)
        )
        return plan.groups if inside else ()

    def events_of(self, plan_id: int) -> list[PlanEvent]:
        """Return the audit trail of a plan."""
        return self.events.get(plan_id, [])

    def envelope_capacity(self, month: date) -> dict[str, EnvelopeCapacity]:
        """No envelope limits are set for the test owner."""
        return {
            pillar: EnvelopeCapacity(pillar=pillar)
            for pillar in ("needs", "wants", "culture", "unexpected")
        }

    def finance_revision(self) -> int:
        """Nothing writes between the reads of one request."""
        return 0

    def wallet(self, account_id: int) -> dict | None:
        """Only wallet 7 belongs to the owner."""
        return {"id": 7, "is_archived": False} if account_id == 7 else None


class Repository:
    """Expose a store under the method names of the repository port."""

    def __init__(self, store: PlanStore) -> None:
        """Wrap one owner's store."""
        self.store = store

    def __getattr__(self, name: str) -> Any:
        """Forward the port's methods; ``events`` maps to ``events_of``."""
        return getattr(self.store, "events_of" if name == "events" else name)


class Balance:
    """Remaining balance R after spending a fixed amount on each earlier day."""

    def remaining_balance(self, plan: BudgetPlan, day_index: int) -> Decimal:
        """Return R = B_spendable - E for the day of the plan."""
        return plan.spendable_budget - SPENT_PER_DAY * (day_index - 1)


class SetupSource:
    """What the database would know about the owner during the monthly setup."""

    def __init__(self, has_plans: bool) -> None:
        """Record whether the owner already has plans."""
        self.plans = has_plans

    def available_balance(self) -> str:
        """Return the sum of the owner's wallets."""
        return "8000000.00"

    def recurring_income(self, after: date) -> list[dict]:
        """No recurring income is scheduled."""
        return []

    def recurring_expenses(self, start: date, end: date) -> list[dict]:
        """One rent payment falls five days from now."""
        due = date.today() + timedelta(days=5)
        row = {
            "description": "Tiền nhà",
            "amount": "2500000.00",
            "next_execution_date": due.isoformat(),
        }
        return [row] if start <= due <= end else []

    def profile(self) -> dict:
        """Payday on the 5th and no monthly savings target."""
        return {"payroll_day": 5, "monthly_savings_target": "0.00"}

    def has_plans(self) -> bool:
        """Return whether the owner already has plans."""
        return self.plans


def seed() -> dict[str, PlanStore]:
    """Owner: current, cancelled and future plans. Other user: a future plan."""
    today = local_today()
    owner = PlanStore(
        [
            build_plan(
                1, seed_input(today - timedelta(days=2), "Kế hoạch hiện hành"), "ACTIVE"
            ),
            build_plan(
                2, seed_input(today - timedelta(days=1), "Kế hoạch đã hủy"), "CANCELLED"
            ),
            build_plan(
                3, seed_input(today + timedelta(days=3), "Kế hoạch tương lai"), "ACTIVE"
            ),
        ],
        next_id=4,
    )
    other = PlanStore(
        [
            build_plan(
                11,
                seed_input(today + timedelta(days=2), "Kế hoạch của người khác"),
                "ACTIVE",
            )
        ],
        next_id=12,
    )
    return {"tv2-owner": owner, "tv2-other": other}


def install_doubles() -> dict[str, PlanStore]:
    """Replace Auth, the plan store and every AI provider for one collection."""
    stores = seed()

    def user(
        credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer)],
    ) -> Iterator[UserContext]:
        if credentials is None or credentials.credentials not in TOKENS:
            raise HTTPException(401, "Sign in with a valid Supabase access token")
        yield UserContext(client=None, user_id=TOKENS[credentials.credentials])

    def plans(
        context: Annotated[UserContext, Depends(get_user_context)],
    ) -> BudgetPlanService:
        return BudgetPlanService(
            Repository(stores[context.user_id]), balance_source=Balance()
        )

    def impact(
        context: Annotated[UserContext, Depends(get_user_context)],
    ) -> PurchaseImpactService:
        return PurchaseImpactService(
            Repository(stores[context.user_id]), balance_source=Balance()
        )

    def setup(
        context: Annotated[UserContext, Depends(get_user_context)],
    ) -> SetupDefaultsService:
        return SetupDefaultsService(SetupSource(bool(stores[context.user_id].plans)))

    app.dependency_overrides[get_user_context] = user
    app.dependency_overrides[get_budget_plan_service] = plans
    app.dependency_overrides[get_purchase_impact_service] = impact
    app.dependency_overrides[get_setup_defaults_service] = setup
    return stores


def width(data: bytes) -> int:
    """Return the pixel width that selects a receipt fixture's behaviour."""
    with Image.open(io.BytesIO(data)) as picture:
        return picture.width


async def primary_receipt(image: bytes, mime_type: str = "image/jpeg") -> ReceiptData:
    """Qwen double: reads the 10 px fixture, times out on the others."""
    CALLS["receipt_primary"] += 1
    if width(image) == QWEN_READS:
        return ReceiptData(
            merchant="Quán TV2", total=Decimal(50000), is_arithmetic_valid=True
        )
    raise CloudVLMError("private provider detail", reason="timeout")


async def gemini(*, model: str, contents: list, config: Any) -> SimpleNamespace:
    """Gemini double for the audio transcript and the backup receipt reader."""
    part = contents[1].inline_data
    if part.mime_type == "audio/wav":
        CALLS["audio"] += 1
        if AUDIO_TIMEOUT_BYTE * 64 in part.data:
            raise TimeoutError
        return SimpleNamespace(parsed={"text": "cà phê 30k"})
    CALLS["receipt_backup"] += 1
    if width(part.data) == BOTH_FAIL:
        return SimpleNamespace(parsed={"merchant_name": "private provider detail"})
    return SimpleNamespace(
        parsed={
            "merchant_name": "Quán TV2",
            "transaction_date": "2026-12-14",
            "total_amount": 50000,
            "items": [
                {"name": "Cơm sườn", "quantity": 1, "price": 30000},
                {"name": "Trà đá", "quantity": 2, "price": 10000},
            ],
            "category": "Ăn uống",
            "confidence_score": 0.0,
            "is_arithmetic_valid": False,
            "currency": "VND",
        }
    )


def install_providers() -> None:
    """Keep every model call inside this process."""
    client = SimpleNamespace(
        aio=SimpleNamespace(
            models=SimpleNamespace(generate_content=gemini), aclose=AsyncMock()
        )
    )
    _gemini.create_client = lambda *args, **kwargs: client

    def no_cloud(*args: Any, **kwargs: Any) -> None:
        raise RuntimeError("TV2 stack never calls the cloud text parser")

    classifier = SimpleNamespace(
        classify=lambda text: ClassificationResult("Ăn uống", 0.92)
    )
    transaction_parser.local_classifier = lambda: classifier
    transaction_parser.create_client = no_cloud
    transaction_parser.NaturalTransactionParser._cloud_category = AsyncMock(
        return_value=None
    )
    app.state.receipt_extractor = SimpleNamespace(
        is_mock=False, extract=primary_receipt
    )


def calls_route() -> dict[str, int]:
    """Expose the provider counters so a collection can prove no call was made."""
    return dict(CALLS)


@contextmanager
def local_stack() -> Iterator[str]:
    """Start one loopback server with fresh doubles and stop it afterwards."""
    CALLS.update(provider_calls())
    install_doubles()
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
        server = uvicorn.Server(uvicorn.Config(app, log_level="error", lifespan="off"))
        thread = threading.Thread(
            target=server.run, kwargs={"sockets": [sock]}, daemon=True
        )
        thread.start()
        try:
            for _ in range(200):
                if server.started:
                    break
                time.sleep(0.025)
            if not server.started:
                raise RuntimeError("Local ASGI server did not start")
            yield f"http://127.0.0.1:{port}"
        finally:
            server.should_exit = True
            thread.join(8)
            app.dependency_overrides.clear()


def write_results(numbers: list[int]) -> None:
    """Join the case table with Newman's JUnit into rows for Testcase API.

    A case is Passed only when every assertion named after its ID passed.
    """
    import csv
    import xml.etree.ElementTree as ElementTree

    outcome: dict[str, list[bool]] = {}
    status: dict[str, str] = {}
    for number in numbers:
        tree = ElementTree.parse(REPORT / f"API{number}.xml")
        for case in tree.iter("testcase"):
            name = case.get("name", "")
            key = name.split(" ", 1)[0]
            outcome.setdefault(key, []).append(case.find("failure") is None)
            if " HTTP " in name and not name.split(" · ")[0].count("·"):
                status[key] = name.split(" HTTP ", 1)[1]
    with open(ROOT / "api_cases.csv", encoding="utf-8-sig", newline="") as stream:
        rows = [row for row in csv.DictReader(stream) if int(row["API"][3:]) in numbers]
    with open(
        REPORT / "testcase-api-results.csv", "w", encoding="utf-8-sig", newline=""
    ) as stream:
        writer = csv.writer(stream)
        writer.writerow(
            [*rows[0].keys(), "Result", "Execution", "Thực tế"] if rows else []
        )
        for row in rows:
            checks = outcome.get(row["ID"], [])
            passed = bool(checks) and all(checks)
            code = status.get(row["ID"], "?")
            actual = f"HTTP {code} · {sum(checks)}/{len(checks)} assertion đạt"
            writer.writerow(
                [*row.values(), "Passed" if passed else "Failed", "Automation", actual]
            )


def main() -> None:
    """Run the selected collections, each on its own fresh stack."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--api", type=int, choices=APIS)
    selected = parser.parse_args().api
    executable = shutil.which("newman.cmd" if os.name == "nt" else "newman")
    if not executable:
        raise SystemExit("Newman 6 is required")
    REPORT.mkdir(exist_ok=True)
    install_providers()
    app.add_api_route("/__tv2/provider-calls", calls_route, include_in_schema=False)
    failed = []
    numbers = [selected] if selected else list(APIS)
    for number in numbers:
        name = f"API{number}"
        with local_stack() as base:
            proc = subprocess.run(
                [
                    executable,
                    "run",
                    str(ROOT / "collections" / f"{name}.postman_collection.json"),
                    "--environment",
                    str(ROOT / "TV2.postman_environment.json"),
                    "--env-var",
                    f"baseUrl={base}",
                    "--working-dir",
                    str(ROOT),
                    "--timeout-request",
                    "15000",
                    "--color",
                    "off",
                    "-r",
                    "cli,junit",
                    "--reporter-junit-export",
                    str(REPORT / f"{name}.xml"),
                ],
                capture_output=True,
                check=False,
                timeout=120,
            )
        (REPORT / f"{name}.log").write_bytes(proc.stdout + proc.stderr)
        print(name, "passed" if proc.returncode == 0 else "FAILED", flush=True)
        if proc.returncode:
            failed.append(name)
    write_results(numbers)
    if failed:
        raise SystemExit("Failed: " + ", ".join(failed))


if __name__ == "__main__":
    main()
