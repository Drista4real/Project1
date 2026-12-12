"""Render wallet, goal and proposal choices for the chat client."""

from collections.abc import Sequence
from decimal import Decimal

from app.domain.budget_plan import StoredProposal
from app.domain.chat import (
    GOAL_NEW,
    GOAL_NEW_SAME_NAME,
    MAX_QUESTION_OPTIONS,
    goal_answer,
    proposal_answer,
    wallet_answer,
)

#: The question the chips of a stored proposal answer.
PROPOSAL_QUESTION = "Bạn muốn làm gì với phương án này?"

#: The question that asks which wallet pays for a purchase.
WALLET_QUESTION = "Bạn trả bằng ví nào?"

#: The longest chip label the chat accepts (ChatQuestionOption.label).
_LABEL_LIMIT = 200


def _single_choice(question: str, options: list[dict]) -> list[dict]:
    if not options:
        return []
    return [{"question": question, "multi_select": False, "options": options}]


def _proposal_fields(
    stored: StoredProposal | None, options: list[dict], caption: str
) -> dict:
    """Render the same answers in the proposal and the question shown on screen."""
    proposal_id = str(stored.id) if stored is not None else None
    chips = []
    for option in options:
        label = option["label"]
        # Only applying a proposal provides evidence of consent.
        answer = (
            proposal_answer(label, proposal_id, option["option_id"])
            if option["action"] == "APPLY" and proposal_id is not None
            else label
        )
        chips.append(
            {
                "proposal_id": proposal_id,
                "option_id": option["option_id"],
                "action": option["action"],
                "label": label,
                "answer": answer,
            }
        )
    choices = [
        {
            "label": chip["label"],
            "amount": None,
            "exclusive": False,
            "answer": chip["answer"],
        }
        for chip in chips
    ]
    return {
        "proposal_id": proposal_id,
        "proposal_status": stored.status if stored is not None else None,
        "expires_at": stored.expires_at.isoformat() if stored is not None else None,
        "chips": chips,
        "questions": _single_choice(caption, choices),
    }


def _chip_label(name: str, suffix: str) -> str:
    """A wallet's chip label within the chat limit; the suffix is never cut.

    A wallet name may be longer than a chip; the answer keeps the full name.
    """
    room = _LABEL_LIMIT - len(suffix)
    shown = name if len(name) <= room else name[: room - 1] + "…"
    return shown + suffix


def wallet_choice(wallets: Sequence[dict]) -> dict:
    """The owner's wallets in use as chips, read from the database (ADR 0014).

    The model never lists a wallet: each chip names a wallet the server read,
    and the id it carries is checked again when the model sends it back. The
    chips stop at the client's limit; every wallet is still in ``wallets``.
    """
    listed = [{"account_id": item["id"], "name": item["name"]} for item in wallets]
    names = [item["name"] for item in listed]
    options = [
        {
            # A shared or cut name is told apart by the wallet id.
            "label": _chip_label(
                item["name"],
                f" (mã ví {item['account_id']})"
                if names.count(item["name"]) > 1 or len(item["name"]) > _LABEL_LIMIT
                else "",
            ),
            "amount": None,
            "exclusive": False,
            "answer": wallet_answer(item["name"], item["account_id"]),
        }
        for item in listed[:MAX_QUESTION_OPTIONS]
    ]
    return {
        "needs_account": True,
        "wallets": listed,
        "questions": _single_choice(WALLET_QUESTION, options),
    }


def _vnd(value: Decimal) -> str:
    """An amount for a caption in the Vietnamese style, cents only when any."""
    shown = f"{value:,.0f}" if value == value.to_integral_value() else f"{value:,.2f}"
    return shown.replace(",", " ").replace(".", ",").replace(" ", ".") + "đ"


#: How a caption names the planning group a purchase is spent from.
GROUP_LABELS = {
    "food": "ăn uống",
    "transport": "đi lại",
    "lifestyle": "mua sắm, giải trí",
    "other": "khác",
}


def proposal_caption(
    review,
    item_name: str | None,
    wallet_name: str | None,
    group_key: str | None = None,
) -> str:
    """The terms an apply chip approves, written by the server (ADR 0015).

    The client shows it above the chips, so a tap never depends on what the
    model chose to say. The names are shortened, never the terms: with the
    longest amounts the caption still fits the 500 characters a question
    holds.
    """
    plan = review.plan
    before = sum((group.daily_amount for group in plan.groups), Decimal("0"))
    parts = []
    if review.below_floor:
        parts.append(
            f"Phương án này dưới sàn sống, thiếu {_vnd(review.floor_shortfall)}."
        )
    purchase = f"Mua {item_name[:150]} " if item_name else "Mua "
    purchase += _vnd(review.purchase_amount)
    if wallet_name:
        purchase += f" bằng ví {wallet_name[:60]}"
    if group_key in GROUP_LABELS:
        purchase += f", nhóm {GROUP_LABELS[group_key]}"
    parts.append(
        f"{purchase}: hạn mức ngày {_vnd(before)} → "
        f"{_vnd(review.proposal.daily_allowance_after)} cho "
        f"{review.remaining_days} ngày còn lại."
    )
    parts.append(PROPOSAL_QUESTION)
    return " ".join(parts)


def proposal_payload(
    review,
    stored,
    *,
    item_name: str | None = None,
    wallet_name: str | None = None,
    group_key: str | None = None,
) -> dict:
    """Render a review and its stored proposal as the tool result.

    Money travels as strings. An infeasible review has no proposal and no
    chip to apply: the reason is the answer.
    """
    from app.application.budget_plan import proposal_options

    plan = review.plan
    proposal = review.proposal
    impact = review.impact
    # Only a live proposal can be applied or cancelled from a chip.
    feasible = proposal is not None and stored is not None and stored.status == "ACTIVE"
    options = proposal_options(review) if feasible else []
    caption = (
        proposal_caption(review, item_name, wallet_name, group_key) if options else ""
    )
    return {
        "level": review.level,
        "reason": review.infeasible_reason or impact.reason,
        "infeasible_reason": review.infeasible_reason,
        "plan_id": plan.id,
        "plan_version": plan.plan_version,
        "purchase_amount": str(review.purchase_amount),
        "is_expensive": impact.is_expensive,
        "large_purchase_policy": impact.large_purchase_policy,
        "remaining_balance": str(review.remaining_balance),
        "remaining_days": review.remaining_days,
        "available_after_purchase": str(review.available),
        "daily_capacity": str(impact.daily_capacity),
        "survival_floor": str(plan.survival_floor),
        "risk_level": impact.risk_level,
        "floor_shortfall": str(review.floor_shortfall),
        "floor_acknowledgement_required": review.below_floor,
        "before": {
            "daily_allowance": str(
                sum((group.daily_amount for group in plan.groups), Decimal("0"))
            ),
            "groups": {
                group.group_key: str(group.daily_amount) for group in plan.groups
            },
        },
        "after": (
            {
                "daily_allowance": str(proposal.daily_allowance_after),
                "groups": {
                    item.group_key: str(item.daily_amount)
                    for item in proposal.allocations
                },
            }
            if proposal is not None
            else None
        ),
        "unallocated_amount": (
            str(proposal.unallocated_amount) if proposal is not None else None
        ),
        "warnings": list(proposal.warnings) if proposal is not None else [],
        **_proposal_fields(stored, options, caption),
    }


#: The question of the goal chips.
GOAL_QUESTION = "Bạn muốn lập kế hoạch cho mục tiêu nào?"

#: The question when a goal in progress already has the name the user gave.
DUPLICATE_GOAL_QUESTION = (
    "Bạn đã có mục tiêu cùng tên. Dùng mục tiêu có sẵn (giữ số tiền và hạn đã "
    "lưu) hay tạo mục tiêu mới?"
)

#: How many goal chips a question offers; "Tạo mục tiêu mới" is the fifth.
MAX_GOAL_CHIPS = MAX_QUESTION_OPTIONS - 1


def goal_choice(goals: Sequence[dict], plan, *, duplicate: bool = False) -> dict:
    """The owner's goals in progress as chips, read from the database.

    The model never names a stored goal: each chip carries a goal the server
    read, and the chat service passes its id on only when the user tapped it
    (ADR 0018, as ADR 0014 for wallets). The goal the current plan names,
    when that plan set money aside, offers two chips: the server states X,
    the plan's savings target, and the tap says whether it was set aside.
    Without a goal to offer the tool asks for the new goal instead.
    """
    if not goals:
        return {"needs_goal": True, "goal_choices": [], "questions": []}
    names = [" ".join(str(goal["name"]).split()).casefold() for goal in goals]
    # The active goal first: it is the one a user most likely continues.
    ordered = sorted(goals, key=lambda goal: goal["id"] != plan.goal_id)
    options: list[dict] = []
    offered: list[dict] = []
    for goal in ordered:
        name = str(goal["name"])
        saves = goal["id"] == plan.goal_id and plan.savings_target > 0
        choices = (True, False) if saves else (None,)
        if len(options) + len(choices) > MAX_GOAL_CHIPS:
            break
        shared = names.count(" ".join(name.split()).casefold()) > 1
        for saved in choices:
            options.append(
                {
                    "label": _goal_label(goal, saved, plan, duplicate, shared),
                    "amount": None,
                    "exclusive": False,
                    "answer": goal_answer(name, goal["id"], saved),
                }
            )
            offered.append({"goal_id": goal["id"], "saved": saved, "name": name})
    new = GOAL_NEW_SAME_NAME if duplicate else GOAL_NEW
    options.append({"label": new, "amount": None, "exclusive": False, "answer": new})
    offered.append({"new": True})
    return {
        "needs_goal": True,
        "goal_choices": offered,
        "questions": _single_choice(
            DUPLICATE_GOAL_QUESTION if duplicate else GOAL_QUESTION, options
        ),
    }


def _goal_label(
    goal: dict, saved: bool | None, plan, duplicate: bool, shared: bool
) -> str:
    """A goal chip's label within the chat limit; its terms are never cut."""
    name = str(goal["name"])
    if saved is True:
        return _chip_label(
            f"Tiếp tục {name}", f", đã để dành {_vnd(plan.savings_target)}"
        )
    if saved is False:
        return _chip_label(f"Tiếp tục {name}", ", chưa để dành")
    prefix = "Dùng mục tiêu có sẵn" if duplicate else "Dùng mục tiêu"
    # Two goals with one name are told apart by their id, as wallets are.
    return _chip_label(
        f"{prefix} {name}", f" (mã mục tiêu {goal['id']})" if shared else ""
    )


def goal_plan_caption(preview) -> str:
    """The terms a goal plan's apply chip approves, written by the server.

    As ``proposal_caption``: the names are shortened, never the terms, so
    the longest amounts still fit the 500 characters a question holds.
    """
    review, goal = preview.review, preview.goal
    parts = []
    if preview.floor_shortfall is not None:
        parts.append(
            f"Phương án này dưới sàn sống, thiếu {_vnd(preview.floor_shortfall)}."
        )
    target = (
        f"Mục tiêu {goal.name[:60]} {_vnd(goal.target_amount)} "
        f"trước {goal.target_date:%d/%m/%Y}"
    )
    if preview.replaced_goal_name:
        target += f", thay mục tiêu {preview.replaced_goal_name[:30]}"
    parts.append(target + ".")
    if goal.saved_amount is not None:
        parts.append(f"Ghi nhận đã để dành {_vnd(goal.saved_amount)}.")
    parts.append(
        f"Từ {review.start_date:%d/%m/%Y}, {review.duration_days} ngày: để dành "
        f"{_vnd(review.savings_target)}, hạn mức ngày "
        f"{_vnd(preview.daily_allowance_before)} → {_vnd(review.daily_allowance)}."
    )
    parts.append(PROPOSAL_QUESTION)
    return " ".join(parts)


def goal_plan_payload(preview) -> dict:
    """Render a goal plan preview as the tool result.

    Money travels as strings. A goal plan that is not applicable or is
    infeasible has no proposal and no chip: its reason is the answer.
    """
    from app.application.goal_plan import goal_plan_options
    from app.domain.goal_plan import REASON_MESSAGES

    review, goal, stored = preview.review, preview.goal, preview.stored
    reason = review.not_applicable_reason or review.infeasible_reason
    live = stored is not None and stored.status == "ACTIVE"
    options = goal_plan_options(preview) if live else []
    return {
        "level": review.level,
        "reason_code": reason,
        "reason": REASON_MESSAGES[reason] if reason else None,
        "plan_id": preview.plan.id,
        "plan_version": preview.plan.plan_version,
        "goal": {
            "goal_id": goal.goal_id,
            "name": goal.name,
            "target_amount": str(goal.target_amount),
            "current_amount": str(goal.current_amount),
            "target_date": goal.target_date.isoformat(),
            "saved_amount": (
                str(goal.saved_amount) if goal.saved_amount is not None else None
            ),
        },
        "replaced_goal_name": preview.replaced_goal_name,
        "remaining_balance": str(preview.remaining_balance),
        "daily_allowance_before": str(preview.daily_allowance_before),
        "floor_shortfall": (
            str(preview.floor_shortfall)
            if preview.floor_shortfall is not None
            else None
        ),
        # The engine's result, exactly as the proposal stores it.
        "review": review.model_dump(mode="json"),
        **_proposal_fields(
            stored, options, goal_plan_caption(preview) if options else ""
        ),
    }
