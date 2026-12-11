"""Supabase persistence for budget plans and the rebalance RPC."""

from collections.abc import Callable
from datetime import UTC, date, datetime
from decimal import Decimal
from typing import Any
from uuid import UUID

from postgrest.exceptions import APIError
from supabase import Client

from app.domain.budget_plan import (
    GROUP_PILLARS,
    OPEN_PLAN_STATUSES,
    PLAN_GROUPS,
    BudgetPlan,
    BudgetPlanCreateInput,
    DailyAllocation,
    EnvelopeCapacity,
    PlanAllocation,
    PlanEvent,
    PlanGroup,
    ProposalDraft,
    RebalanceResult,
    StoredProposal,
    local_date,
    plan_end_date,
)
from app.domain.transactions import TransactionError

_PILLARS = ("needs", "wants", "culture", "unexpected")

#: Why a simulation or proposal cannot run when the finance revision is unreadable.
FINANCE_REVISION_UNAVAILABLE = (
    "Hệ thống chưa sẵn sàng cho tính năng này, hãy thử lại sau."
)


def _decimal(value: Any) -> Decimal:
    """Read a numeric column without losing cent precision."""
    if value is None:
        return Decimal("0")
    return Decimal(str(value))


def _month_start(value: date) -> date:
    return value.replace(day=1)


class SupabaseBudgetPlanRepository:
    """All budget plan reads and writes stay scoped to the owner."""

    def __init__(
        self,
        client: Client,
        user_id: str,
        clock: Callable[[], datetime] | None = None,
    ) -> None:
        self.client = client
        self.user_id = user_id
        self.clock = clock or (lambda: datetime.now(UTC))

    # -- plans ---------------------------------------------------------------

    def create(self, data: BudgetPlanCreateInput) -> BudgetPlan:
        """Store a plan through ``create_budget_plan`` (ADR 0017).

        Only the setup answers travel: the database computes the plan and
        every daily row itself, so no client chooses an allocation. A
        repeated idempotency key returns the plan already stored, and the
        function answers the same way to two requests racing on one key, so
        the groups are read back from the stored rows, never these answers.
        """
        if data.idempotency_key is not None:
            existing = self._find_by_idempotency_key(data.idempotency_key)
            if existing is not None:
                return existing
        params = {
            "p_title": data.title,
            "p_total_income": str(data.total_income),
            "p_duration_days": data.duration_days,
            "p_savings_target": str(data.savings_target),
            "p_fixed_expenses": str(data.fixed_expenses),
            "p_survival_floor_override": (
                str(data.survival_floor_override)
                if data.survival_floor_override is not None
                else None
            ),
            "p_food_ratio": data.group_ratios.food,
            "p_transport_ratio": data.group_ratios.transport,
            "p_lifestyle_ratio": data.group_ratios.lifestyle,
            "p_start_date": data.start_date.isoformat(),
            "p_idempotency_key": (
                str(data.idempotency_key) if data.idempotency_key is not None else None
            ),
        }
        try:
            stored = self.client.rpc("create_budget_plan", params).execute().data
        except APIError as error:
            raise _rpc_error(error) from error
        if not stored:
            raise TransactionError(409, "Unable to create budget plan")
        record = stored[0] if isinstance(stored, list) else stored
        return _to_plan(record, self._created_groups(record))

    def get(self, plan_id: int) -> BudgetPlan:
        """Return one plan owned by the authenticated user."""
        result = (
            self.client.table("budget_plans")
            .select("*")
            .eq("user_id", self.user_id)
            .eq("id", plan_id)
            .execute()
        )
        if not result.data:
            raise TransactionError(404, "Budget plan not found")
        record = result.data[0]
        return _to_plan(record, self._groups_from_allocations(record))

    def list_plans(self, active_only: bool, limit: int, offset: int) -> dict:
        """List plans owned by the authenticated user.

        Open plans past their last day are expired first, so ``active_only``
        never returns an expired plan.
        """
        if active_only:
            self.expire_overdue()
        query = self.client.table("budget_plans").select("*", count="exact")
        query = query.eq("user_id", self.user_id)
        if active_only:
            query = query.in_("status", list(OPEN_PLAN_STATUSES))
        result = (
            query.order("id", desc=True)
            .range(offset, offset + limit - 1)
            .execute()
        )
        groups = self._shown_groups(result.data)
        items = [_to_plan(record, groups[record["id"]]) for record in result.data]
        return {
            "items": items,
            "total": result.count or 0,
            "limit": limit,
            "offset": offset,
        }

    def expire_overdue(self) -> int:
        """Mark the owner's open plans past their last day as ``EXPIRED``.

        ``expire_overdue_budget_plans`` decides the day on the database's
        Vietnam clock, so no caller expires a plan early (ADR 0017). Returns
        how many plans expired.
        """
        try:
            expired = (
                self.client.rpc("expire_overdue_budget_plans", {}).execute().data
            )
        except APIError as error:
            raise _rpc_error(error) from error
        return int(expired or 0)

    def allocations(self, plan_id: int) -> list[DailyAllocation]:
        """Return the daily projection of a plan."""
        result = (
            self.client.table("daily_allocations")
            .select("*")
            .eq("plan_id", plan_id)
            .order("day_index")
            .order("group_key")
            .execute()
        )
        return [
            DailyAllocation(
                day_index=row["day_index"],
                alloc_date=date.fromisoformat(row["alloc_date"]),
                group_key=row["group_key"],
                pillar=row["pillar"],
                amount=_decimal(row["amount"]),
                actual_spent=_decimal(row["actual_spent"]),
            )
            for row in result.data
        ]

    def events(self, plan_id: int) -> list[PlanEvent]:
        """Return the audit trail of a plan."""
        result = (
            self.client.table("budget_plan_events")
            .select("*")
            .eq("plan_id", plan_id)
            .eq("user_id", self.user_id)
            .order("id")
            .execute()
        )
        return [
            PlanEvent(
                id=row["id"],
                plan_id=row["plan_id"],
                event_type=row["event_type"],
                proposal=row.get("proposal") or {},
                accepted=row.get("accepted") or {},
                before_state=row.get("before_state"),
                after_state=row.get("after_state"),
                created_at=row.get("created_at"),
            )
            for row in result.data
        ]

    def envelope_capacity(self, month: date) -> dict[str, EnvelopeCapacity]:
        """Read the configured envelope limits that constrain a plan."""
        month_start = _month_start(month)
        result = (
            self.client.table("budgets")
            .select("id, category_id, pillar, limit_amount, month_year")
            .eq("user_id", self.user_id)
            .eq("month_year", month_start.isoformat())
            .execute()
        )
        capacity = {
            pillar: EnvelopeCapacity(pillar=pillar) for pillar in _PILLARS
        }
        total_budget: Decimal | None = None
        category_totals: dict[str, Decimal] = {}
        category_pillars: dict[int, str | None] = {}
        for row in result.data:
            if row["category_id"] is None and row["pillar"] is None:
                total_budget = (total_budget or Decimal("0")) + _decimal(
                    row["limit_amount"]
                )
            elif row["category_id"] is None and row["pillar"] is not None:
                entry = capacity[row["pillar"]]
                entry.pillar_envelope = (
                    entry.pillar_envelope or Decimal("0")
                ) + _decimal(row["limit_amount"])
            else:
                category_totals[row["category_id"]] = (
                    category_totals.get(row["category_id"], Decimal("0"))
                    + _decimal(row["limit_amount"])
                )
        if category_totals:
            categories = (
                self.client.table("categories")
                .select("id, pillar")
                .in_("id", list(category_totals))
                .execute()
            )
            category_pillars = {
                row["id"]: row.get("pillar") for row in categories.data
            }
        for category_id, amount in category_totals.items():
            pillar = category_pillars.get(category_id)
            if pillar not in capacity:
                continue
            entry = capacity[pillar]
            entry.category_limit_total += amount
        if total_budget is not None:
            for entry in capacity.values():
                entry.total_budget = total_budget
        return capacity

    def confirm_proposal(
        self,
        proposal_id: UUID,
        option_id: str,
        confirmation_message_id: int,
        idempotency_key: UUID,
    ) -> RebalanceResult:
        """Apply a stored proposal through the RPC that recomputes it (ADR 0015).

        Only the proposal, the option, the message that carries the user's
        tap and the key travel: the database reads the price, the wallet, E
        and the cut itself. A conflict keeps the database's sentence, which
        says what changed.
        """
        try:
            data: dict[str, Any] | None = (
                self.client.rpc(
                    "confirm_budget_plan_proposal",
                    {
                        "p_proposal_id": str(proposal_id),
                        "p_option_id": option_id,
                        "p_confirmation_message_id": confirmation_message_id,
                        "p_idempotency_key": str(idempotency_key),
                    },
                )
                .execute()
                .data
            )
        except APIError as error:
            if error.code == "PT409" and error.message:
                raise TransactionError(409, error.message) from error
            raise _rpc_error(error) from error
        if not data:
            raise TransactionError(409, "Đề xuất chưa được áp dụng.")
        return _rebalance_result(data)

    def confirm_goal_proposal(
        self,
        proposal_id: UUID,
        option_id: str,
        confirmation_message_id: int,
        idempotency_key: UUID,
    ) -> dict:
        """Apply a stored goal plan through the RPC that recomputes it (ADR 0018).

        As ``confirm_proposal``: only the proposal, the option, the tap and
        the key travel. The receipt is returned as the database wrote it, so
        every figure the assistant may quote comes from the database.
        """
        try:
            data = (
                self.client.rpc(
                    "confirm_goal_plan_proposal",
                    {
                        "p_proposal_id": str(proposal_id),
                        "p_option_id": option_id,
                        "p_confirmation_message_id": confirmation_message_id,
                        "p_idempotency_key": str(idempotency_key),
                    },
                )
                .execute()
                .data
            )
        except APIError as error:
            if error.code == "PT409" and error.message:
                raise TransactionError(409, error.message) from error
            raise _rpc_error(error) from error
        if not data:
            raise TransactionError(409, "Đề xuất chưa được áp dụng.")
        return dict(data[0] if isinstance(data, list) else data)

    def goal(self, goal_id: int) -> dict | None:
        """The owner's saving goal, or None when it is not theirs."""
        result = (
            self.client.table("saving_goals")
            .select("id, name, target_amount, current_amount, target_date, status")
            .eq("user_id", self.user_id)
            .eq("id", goal_id)
            .execute()
        )
        return result.data[0] if result.data else None

    def goals_in_progress(self) -> list[dict]:
        """The owner's goals in progress (id, name), the newest first."""
        result = (
            self.client.table("saving_goals")
            .select("id, name")
            .eq("user_id", self.user_id)
            .eq("status", "in_progress")
            .order("created_at", desc=True)
            .order("id", desc=True)
            .execute()
        )
        return list(result.data or [])

    # -- proposals -----------------------------------------------------------

    def finance_revision(self) -> int:
        """The owner's finance revision (ADR 0013); a user without a row is at 0.

        Every simulation and proposal reads it, so a failure, such as a
        database still without 202611290001, is a 503 the user can read.
        """
        try:
            result = (
                self.client.table("finance_revisions")
                .select("revision")
                .eq("user_id", self.user_id)
                .execute()
            )
        except APIError as error:
            raise TransactionError(503, FINANCE_REVISION_UNAVAILABLE) from error
        return int(result.data[0]["revision"]) if result.data else 0

    def wallet(self, account_id: int) -> dict | None:
        """The owner's wallet, or None when it is not theirs."""
        result = (
            self.client.table("accounts")
            .select("id, name, is_archived")
            .eq("user_id", self.user_id)
            .eq("id", account_id)
            .execute()
        )
        return result.data[0] if result.data else None

    def wallets(self) -> list[dict]:
        """The owner's wallets in use, oldest first."""
        result = (
            self.client.table("accounts")
            .select("id, name")
            .eq("user_id", self.user_id)
            .eq("is_archived", False)
            .order("id")
            .execute()
        )
        return list(result.data or [])

    def create_proposal(self, draft: ProposalDraft) -> StoredProposal:
        """Store a proposal through the function that checks its bindings.

        The function refuses a stale plan version or revision and another
        day with PT409, so a proposal never outlives the data it was read
        from. The owner comes from the JWT, never from the payload.
        """
        params = {
            "p_kind": draft.kind,
            "p_plan_id": draft.plan_id,
            "p_plan_version": draft.plan_version,
            "p_source_revision": draft.source_revision,
            "p_local_date": draft.local_date.isoformat(),
            "p_amount": str(draft.amount),
            "p_options": draft.options,
            "p_digest": draft.digest,
            "p_algorithm_version": draft.algorithm_version,
            "p_floor_acknowledgement_required": draft.floor_acknowledgement_required,
            "p_idempotency_key": str(draft.idempotency_key),
            "p_request_fingerprint": draft.request_fingerprint,
            "p_account_id": draft.account_id,
            "p_category_id": draft.category_id,
            "p_group_key": draft.group_key,
            "p_description": draft.description,
            "p_chat_session_id": draft.chat_session_id,
        }
        if draft.kind == "GOAL":
            # Only a goal proposal names them, so a purchase sends the
            # parameters every version of the function takes.
            goal = draft.model_dump(
                mode="json",
                include={
                    "goal_id",
                    "goal_name",
                    "goal_target_amount",
                    "goal_current_amount",
                    "goal_target_date",
                    "goal_saved_amount",
                },
            )
            params |= {f"p_{name}": value for name, value in goal.items()}
        try:
            data = (
                self.client.rpc("create_budget_plan_proposal", params).execute().data
            )
        except APIError as error:
            # The database's sentence says what changed: the plan, the day,
            # the revision or the goal.
            if error.code == "PT409" and error.message:
                raise TransactionError(409, error.message) from error
            raise _rpc_error(error) from error
        if not data:
            raise TransactionError(409, "Không lưu được đề xuất.")
        row = data[0] if isinstance(data, list) else data
        return StoredProposal.model_validate(row)

    # -- helpers -------------------------------------------------------------

    def _find_by_idempotency_key(self, key: UUID) -> BudgetPlan | None:
        """Return the plan already stored under an idempotency key."""
        result = (
            self.client.table("budget_plans")
            .select("*")
            .eq("user_id", self.user_id)
            .eq("idempotency_key", str(key))
            .execute()
        )
        if not result.data:
            return None
        record = result.data[0]
        return _to_plan(record, self._groups_from_allocations(record))

    def _created_groups(self, record: dict[str, Any]) -> tuple[PlanGroup, ...]:
        """A new plan's groups, from its first and last stored day.

        Every day before the last holds the daily amount and the last day the
        remainder, so a group's total is daily x (n - 1) + last: the figures
        ``compute_plan_totals`` gives, read from the rows that were stored.
        """
        days = int(record["duration_days"])
        result = (
            self.client.table("daily_allocations")
            .select("group_key, pillar, day_index, amount")
            .eq("plan_id", record["id"])
            .in_("day_index", sorted({1, days}))
            .execute()
        )
        amounts = {
            (row["group_key"], row["day_index"]): _decimal(row["amount"])
            for row in result.data
        }
        return tuple(
            PlanGroup(
                group_key=key,  # type: ignore[arg-type]
                pillar=GROUP_PILLARS[key],
                daily_amount=amounts[(key, 1)],
                total_amount=amounts[(key, 1)] * (days - 1) + amounts[(key, days)],
            )
            for key in PLAN_GROUPS
        )

    def groups_on(self, plan_id: int, day: date) -> tuple[PlanGroup, ...]:
        """The plan's groups on exactly ``day``, or none when a group lacks a row.

        The engine computes from this; another day never stands in for it.
        """
        result = (
            self.client.table("daily_allocations")
            .select("*")
            .eq("plan_id", plan_id)
            .eq("alloc_date", day.isoformat())
            .order("group_key")
            .execute()
        )
        rows = [row for row in result.data or [] if row["group_key"] in PLAN_GROUPS]
        if {row["group_key"] for row in rows} != set(PLAN_GROUPS):
            return ()
        return tuple(_group(row) for row in rows)

    def _shown_groups(
        self, records: list[dict[str, Any]]
    ) -> dict[int, tuple[PlanGroup, ...]]:
        """The groups ``get()`` shows, for a page of plans in one read.

        Each plan's day is the one ``get()`` lands on when the plan has rows
        for every day: its start before it starts, today while it runs, its
        last day after it ends. A page holds at most 100 plans of a few rows
        each, well under the PostgREST row cap. A plan without rows on that
        day falls back to ``get()``'s own read, so both always agree.
        """
        if not records:
            return {}
        today = local_date(self.clock())
        days: dict[int, str] = {}
        for record in records:
            start = date.fromisoformat(record["start_date"])
            end = plan_end_date(start, int(record["duration_days"]))
            days[record["id"]] = min(max(today, start), end).isoformat()
        result = (
            self.client.table("daily_allocations")
            .select("*")
            .or_(
                ",".join(
                    f"and(plan_id.eq.{plan_id},alloc_date.eq.{day})"
                    for plan_id, day in days.items()
                )
            )
            .order("plan_id")
            .order("group_key")
            .execute()
        )
        found: dict[int, list[PlanGroup]] = {}
        for row in result.data or []:
            if days.get(row["plan_id"]) == row["alloc_date"]:
                found.setdefault(row["plan_id"], []).append(_group(row))
        return {
            record["id"]: (
                tuple(found[record["id"]])
                if record["id"] in found
                else self._groups_from_allocations(record)
            )
            for record in records
        }

    def _groups_from_allocations(self, record: dict[str, Any]) -> tuple[PlanGroup, ...]:
        """The groups shown for a plan: the allocation in effect today.

        A rebalance rewrites the days from today on, so day 1 may still hold
        the original amounts. Before the plan starts its first day is shown;
        after it ends, its last day. The engine reads ``groups_on`` instead.
        """
        start_date = date.fromisoformat(record["start_date"])
        day = max(local_date(self.clock()), start_date)
        result = (
            self.client.table("daily_allocations")
            .select("*")
            .eq("plan_id", record["id"])
            .lte("alloc_date", day.isoformat())
            .order("alloc_date", desc=True)
            .order("group_key")
            .limit(len(GROUP_PILLARS))
            .execute()
        )
        rows = result.data or []
        return tuple(
            _group(row) for row in rows if row["alloc_date"] == rows[0]["alloc_date"]
        )


def _group(row: dict[str, Any]) -> PlanGroup:
    """A plan group from one stored allocation row."""
    return PlanGroup(
        group_key=row["group_key"],
        pillar=row["pillar"],
        daily_amount=_decimal(row["amount"]),
        total_amount=_decimal(row["amount"]),
    )


def _to_plan(record: dict[str, Any], groups: tuple[PlanGroup, ...]) -> BudgetPlan:
    """Build a plan from a stored row.

    The row is read through a mapping, so a missing optional column reads
    as absent instead of raising.
    """
    return BudgetPlan(
        id=int(record["id"]),
        title=record["title"],
        status=record["status"],
        total_income=_decimal(record["total_income"]),
        duration_days=int(record["duration_days"]),
        savings_target=_decimal(record["savings_target"]),
        fixed_expenses=_decimal(record["fixed_expenses"]),
        start_date=date.fromisoformat(record["start_date"]),
        spendable_budget=_decimal(record["spendable_budget"]),
        daily_allowance=_decimal(record["daily_allowance"]),
        survival_floor=_decimal(record.get("survival_floor")),
        plan_version=int(record["plan_version"]),
        config_version=record["config_version"],
        groups=groups,
        idempotency_key=(
            UUID(record["idempotency_key"])
            if record.get("idempotency_key")
            else None
        ),
        goal_id=record.get("goal_id"),
        created_at=record.get("created_at"),
        updated_at=record.get("updated_at"),
    )


def _rebalance_result(data: dict[str, Any]) -> RebalanceResult:
    """Read the receipt ``confirm_budget_plan_proposal`` returns."""
    return RebalanceResult(
        plan_id=int(data["plan_id"]),
        plan_version=int(data["plan_version"]),
        rebalanced=bool(data.get("rebalanced", True)),
        before={
            key: _decimal(value) for key, value in (data.get("before") or {}).items()
        },
        after={
            key: _decimal(value) for key, value in (data.get("after") or {}).items()
        },
        daily_allowance_before=_decimal(data.get("daily_allowance_before")),
        daily_allowance_after=_decimal(data.get("daily_allowance_after")),
        survival_floor=_decimal(data.get("survival_floor")),
        transaction_id=data.get("transaction_id"),
        warnings=tuple(data.get("warnings") or ()),
    )


def _rpc_error(error: APIError) -> TransactionError:
    """Translate a database error into an actionable API error.

    The rebalance function raises the PostgREST code `PT409` for a stale
    plan version. A plain `40001` would not work: PostgREST treats a
    serialization failure as transient and retries it forever, so the request
    would hang instead of answering with a conflict.
    """
    code = error.code
    if code in {"PT409", "40001"}:
        return TransactionError(409, "Kế hoạch đã thay đổi, hãy tải lại.")
    if code in {"PT403", "42501"}:
        return TransactionError(403, "Kế hoạch không khả dụng.")
    if code == "23505":
        return TransactionError(409, "Kế hoạch đã tồn tại.")
    if code in {"PT422", "23514", "22023"}:
        return TransactionError(422, error.message)
    return TransactionError(503, "Data service unavailable")


def allocations_from_groups(groups: tuple[PlanGroup, ...]) -> list[PlanAllocation]:
    """Convert plan groups into rebalance allocation entries."""
    return [
        PlanAllocation(
            group_key=group.group_key,
            pillar=group.pillar,
            daily_amount=group.daily_amount,
        )
        for group in groups
    ]
