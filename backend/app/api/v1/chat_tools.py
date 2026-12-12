"""Composition root for the assistant's tools.

Each tool is bound here to the deterministic service that implements it. The
handlers never compute money themselves: they translate validated arguments
into a service call and render the result as plain JSON (ADR 0009).
"""

import logging
from collections.abc import Sequence
from datetime import date
from decimal import Decimal
from uuid import UUID

from app.application.budget_plan import (
    PURCHASE_NEEDS_A_PLAN_MESSAGE,
    find_current_plan,
)
from app.application.chat import ChatService
from app.application.chat_tools import (
    AskUserQuestionArgs,
    ConfirmGoalPlanArgs,
    ConfirmRebalanceArgs,
    CreateBudgetPlanArgs,
    ProposeGoalPlanArgs,
    ProposeRebalanceArgs,
    QuestionOptionArgs,
    SearchNearbySimilarPlacesArgs,
    SimulatePurchaseImpactArgs,
    SumAmountsArgs,
    ToolHandler,
    ToolRegistry,
    ToolSpec,
    ratio_amount,
)
from app.domain.budget_plan import (
    BudgetPlanCreateInput,
    GroupRatios,
    current_moment,
    local_date,
    plan_day,
)
from app.domain.chat import (
    GOAL_NEW,
    GOAL_NEW_SAME_NAME,
    MAX_QUESTION_OPTIONS,
    PlacesSearch,
    deadline_answer,
    deadline_label,
    goal_answer,
    months_later,
    proposal_answer,
    same_goal_name,
    wallet_answer,
)
from app.domain.transactions import TransactionError
from app.infrastructure.ai.chat.gemini_chat import (
    SYSTEM_PROMPT,
    GeminiChatModel,
)
from app.infrastructure.repositories.budget_plans import (
    SupabaseBudgetPlanRepository,
)

logger = logging.getLogger(__name__)

_CREATE_PLAN_DESCRIPTION = (
    "Tạo kế hoạch chi tiêu theo số ngày từ tổng thu nhập, chi phí cố định và "
    "mục tiêu tiết kiệm. Chỉ gọi khi đã biết đủ 4 thông tin và người dùng "
    "đã nói rõ muốn lập kế hoạch."
)

_IMPACT_DESCRIPTION = (
    "Kiểm tra một khoản mua sắp thực hiện có còn nằm trong hạn mức ngày của "
    "kế hoạch hay không. Trả về mức cảnh báo và hạn mức còn lại."
)

_PROPOSE_DESCRIPTION = (
    "Xem trước phương án chia lại hạn mức ngày cho một khoản mua, khi người "
    "dùng muốn xem phương án. Chỉ đọc dữ liệu tài chính, không ghi giao dịch "
    "hay sửa kế hoạch; chỉ lưu một bản đề xuất để người dùng xác nhận sau. "
    "Trả về trước/sau, cảnh báo, lý do không khả thi, tiền chưa phân bổ và "
    "các lựa chọn để người dùng bấm. account_id chỉ lấy từ ví mà công cụ đã "
    "đưa ra (mã ví trong lựa chọn người dùng bấm); chưa có thì bỏ trống để "
    "công cụ hỏi ví."
)

_PLACES_DESCRIPTION = (
    "Tìm các địa điểm gần người dùng tương đương với món họ đang hỏi, lọc "
    "theo đánh giá, mức giá và trạng thái đang mở cửa."
)

_REBALANCE_DESCRIPTION = (
    "Áp dụng một phương án đã lưu của propose_rebalance: ghi khoản mua và chia "
    "lại hạn mức những ngày còn lại. Chỉ gọi khi tin nhắn mới nhất của người "
    "dùng là lựa chọn họ vừa bấm trên chip áp dụng (có \"mã đề xuất "
    "<proposal_id>/<option_id>\"); chép đúng proposal_id và option_id từ đó. "
    "Không gọi khi người dùng chỉ nói dự định mua hay \"mua luôn\": hãy gọi "
    "propose_rebalance để họ xem phương án trước."
)

_ASK_DESCRIPTION = (
    "Hỏi người dùng một hoặc nhiều câu hỏi có lựa chọn. Gộp TẤT CẢ các câu "
    "hỏi còn thiếu vào MỘT lần gọi này (tối đa 5 câu). Dùng khi cần người dùng "
    "chọn một trong vài hướng đi tiếp, thay vì hỏi họ phải tự diễn đạt. Mỗi câu "
    "tối đa 5 lựa chọn, mỗi lựa chọn ngắn gọn và dễ đọc. Đặt multi_select=true "
    "khi người dùng được chọn nhiều; đặt exclusive=true cho đáp án loại trừ như "
    "'không có'. Với câu hỏi về số tiền, dùng ratio và base_amount thay vì tự "
    "tính ra con số. Với câu hỏi hạn của mục tiêu, dùng months_ahead (3, 6, 12) "
    "thay vì tự tính ngày: máy chủ ghi ngày lên lựa chọn. Không tự thêm lựa "
    "chọn 'Khác': người dùng luôn có ô nhập tự do."
)

_SUM_DESCRIPTION = (
    "Cộng tổng các khoản tiền người dùng đã chọn. Dùng khi cần tổng chi phí "
    "cố định hoặc tổng một nhóm khoản chi. Không tự cộng trong đầu."
)

_GOAL_PROPOSE_DESCRIPTION = (
    "Xem trước kế hoạch theo mục tiêu tiết kiệm: một kế hoạch mới từ ngày mai "
    "đến hết kế hoạch hiện tại, chi từ số tiền còn lại và để dành cho mục tiêu. "
    "Chỉ lưu một bản đề xuất để người dùng bấm xác nhận; không sửa kế hoạch hay "
    "mục tiêu. Mục tiêu đã có: gọi không kèm name để công cụ đưa chip chọn mục "
    "tiêu; máy chủ tự điền goal_id và saved_previous_target theo chip người "
    "dùng bấm, đừng tự đặt. Mục tiêu mới: name, target_date (YYYY-MM-DD) và "
    "đúng một nguồn số tiền: target_amount người dùng đã gõ, hoặc ratio cùng "
    "base_amount là con số người dùng đã nói, chép nguyên văn. Không tự nghĩ "
    "ra số tiền hay ngày."
)

_GOAL_CONFIRM_DESCRIPTION = (
    "Áp dụng một kế hoạch mục tiêu đã lưu của propose_goal_plan. Chỉ gọi khi "
    "tin nhắn mới nhất của người dùng là lựa chọn họ vừa bấm trên chip áp dụng "
    "(có \"mã đề xuất <proposal_id>/<option_id>\"); chép đúng proposal_id và "
    "option_id từ đó."
)


def _plan_input(arguments: CreateBudgetPlanArgs) -> BudgetPlanCreateInput:
    """Turn validated arguments into the engine's plan input."""
    return BudgetPlanCreateInput(
        total_income=arguments.total_income,
        duration_days=arguments.duration_days,
        savings_target=arguments.savings_target,
        fixed_expenses=arguments.fixed_expenses,
        survival_floor_override=arguments.survival_floor_override,
        group_ratios=GroupRatios(),
        idempotency_key=_optional_uuid(arguments.idempotency_key),
    )


def _optional_uuid(value: str | None) -> UUID | None:
    """Read an optional UUID sent by the model or the client."""
    if not value:
        return None
    try:
        return UUID(value)
    except ValueError:
        return None


def _required_uuid(value: str | None) -> UUID:
    """Read the UUID a writing tool must carry.

    The server derives the key before the tool runs, so a missing key means
    the call did not come through the chat turn and must not be guessed.
    """
    key = _optional_uuid(value)
    if key is None:
        raise TransactionError(422, "Thiếu idempotency key.")
    return key


def _create_budget_plan_handler(client, user_id: str):
    """Bind the plan creation tool to the deterministic budget service."""

    async def handler(arguments: CreateBudgetPlanArgs) -> dict:
        from app.application.budget_plan import BudgetPlanService

        repository = SupabaseBudgetPlanRepository(client, user_id)
        service = BudgetPlanService(repository)
        plan = service.create(_plan_input(arguments))
        return {
            "plan_id": plan.id,
            "status": plan.status,
            "total_income": str(plan.total_income),
            "duration_days": plan.duration_days,
            "savings_target": str(plan.savings_target),
            "fixed_expenses": str(plan.fixed_expenses),
            "spendable_budget": str(plan.spendable_budget),
            "daily_allowance": str(plan.daily_allowance),
            "survival_floor": str(plan.survival_floor),
            "plan_version": plan.plan_version,
            "groups": [
                {
                    "group_key": group.group_key,
                    "pillar": group.pillar,
                    "daily_amount": str(group.daily_amount),
                    "total_amount": str(group.total_amount),
                }
                for group in plan.groups
            ],
        }

    return handler


def _simulate_purchase_impact_handler(client, user_id: str):
    """Bind the purchase simulation tool to the impact service."""

    async def handler(arguments: SimulatePurchaseImpactArgs) -> dict:
        from app.application.budget_plan import PurchaseImpactService
        from app.infrastructure.repositories.plan_balance import (
            SupabasePlanBalanceSource,
        )

        # One moment for the plan, its allocation and E.
        moment = current_moment()
        today = local_date(moment)
        repository = SupabaseBudgetPlanRepository(client, user_id, clock=lambda: moment)
        plan = _current_plan(repository, today)
        service = PurchaseImpactService(
            repository,
            balance_source=SupabasePlanBalanceSource(
                client, user_id, clock=lambda: moment
            ),
            today=lambda: today,
        )
        result = service.simulate(_impact_request(arguments, plan, today))
        return result.model_dump(mode="json")

    return handler


def _current_plan(repository, today: date):
    """The owner's current plan, chosen by the server: the model cannot know it."""
    plan = find_current_plan(repository, today)
    if plan is None:
        raise TransactionError(409, PURCHASE_NEEDS_A_PLAN_MESSAGE)
    return plan


def _impact_request(arguments: SimulatePurchaseImpactArgs, plan, today: date):
    """Build the impact request for the current plan on ``today``."""
    from app.domain.budget_plan import PurchaseImpactRequest

    return PurchaseImpactRequest(
        plan_id=plan.id,
        current_day=plan_day(plan, today),
        amount=arguments.price,
        group_key=arguments.group_key,
        category=arguments.category or arguments.item_name,
    )


def _propose_rebalance_handler(client, user_id: str):
    """Bind the proposal tool to the shared review of the budget service.

    It writes no transaction, allocation or event, only the proposal row.
    Choosing the current plan may still mark an overdue plan ``EXPIRED``, as
    every path that chooses it does. Every figure the assistant may quote is
    in the result.
    """

    async def handler(arguments: ProposeRebalanceArgs) -> dict:
        from app.application.budget_plan import BudgetPlanService
        from app.infrastructure.repositories.plan_balance import (
            SupabasePlanBalanceSource,
        )

        # The revision is read first. E has no created_at bound: it holds
        # every committed expense inside its window, whatever the database
        # stamped. A write committed before the function locks the revision
        # row raised the revision, so the function answers PT409; a write
        # that reaches its trigger after that lock leaves a proposal that is
        # stale once it commits, and the confirmation must refuse it by
        # revision (ADR 0013).
        revision = SupabaseBudgetPlanRepository(client, user_id).finance_revision()
        # One moment for the plan, its allocation, E and the proposal's day.
        moment = current_moment()
        today = local_date(moment)
        repository = SupabaseBudgetPlanRepository(client, user_id, clock=lambda: moment)
        plan = _current_plan(repository, today)
        service = BudgetPlanService(
            repository,
            balance_source=SupabasePlanBalanceSource(
                client, user_id, clock=lambda: moment
            ),
            today=lambda: today,
        )
        review, stored = service.create_proposal(
            plan.id,
            arguments.price,
            source_revision=revision,
            group_key=arguments.group_key,
            description=arguments.item_name,
            account_id=arguments.account_id,
            category_id=arguments.category_id,
        )
        wallet = (
            repository.wallet(arguments.account_id)
            if stored is not None and arguments.account_id is not None
            else None
        )
        payload = proposal_payload(
            review,
            stored,
            item_name=arguments.item_name,
            wallet_name=wallet["name"] if wallet else None,
            group_key=arguments.group_key,
        )
        # A feasible purchase without a wallet is stored once the user picks one.
        needs_account = review.proposal is not None and arguments.account_id is None
        payload["needs_account"] = needs_account
        if needs_account:
            payload.update(wallet_choice(repository.wallets()))
        return payload

    return handler


#: The question that asks which wallet pays for a purchase.
WALLET_QUESTION = "Bạn trả bằng ví nào?"

#: The longest chip label the chat accepts (ChatQuestionOption.label).
_LABEL_LIMIT = 200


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
    questions = (
        [{"question": WALLET_QUESTION, "multi_select": False, "options": options}]
        if options
        else []
    )
    return {"needs_account": True, "wallets": listed, "questions": questions}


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
    feasible = (
        proposal is not None and stored is not None and stored.status == "ACTIVE"
    )
    chips = (
        [
            {
                "proposal_id": str(stored.id),
                "option_id": option["option_id"],
                "action": option["action"],
                "label": option["label"],
                # Only an apply chip is evidence; postponing applies nothing.
                "answer": (
                    proposal_answer(
                        option["label"], str(stored.id), option["option_id"]
                    )
                    if option["action"] == "APPLY"
                    else option["label"]
                ),
            }
            for option in proposal_options(review)
        ]
        if feasible
        else []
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
        "proposal_id": str(stored.id) if stored is not None else None,
        "proposal_status": stored.status if stored is not None else None,
        "expires_at": stored.expires_at.isoformat() if stored is not None else None,
        "chips": chips,
        # The client renders chips from questions and sends back the answer.
        "questions": (
            [
                {
                    "question": proposal_caption(
                        review, item_name, wallet_name, group_key
                    ),
                    "multi_select": False,
                    "options": [
                        {
                            "label": chip["label"],
                            "amount": None,
                            "exclusive": False,
                            "answer": chip["answer"],
                        }
                        for chip in chips
                    ],
                }
            ]
            if chips
            else []
        ),
    }


def _confirm_rebalance_handler(client, user_id: str):
    """Bind the confirm tool to the RPC that applies a stored proposal.

    Nothing is read or computed here: the database checks the tap, the
    proposal, the wallet and the revision, and recomputes E and the cut
    (ADR 0015). Without the message of the tap nothing is sent.
    """

    async def handler(arguments: ConfirmRebalanceArgs) -> dict:
        if arguments.confirmation_message_id is None:
            raise TransactionError(422, CONFIRM_NEEDS_A_TAP)
        result = SupabaseBudgetPlanRepository(client, user_id).confirm_proposal(
            UUID(arguments.proposal_id),
            arguments.option_id,
            arguments.confirmation_message_id,
            _required_uuid(arguments.idempotency_key),
        )
        return result.model_dump(mode="json")

    return handler


#: Why the confirm tool writes nothing without the user's tap.
CONFIRM_NEEDS_A_TAP = "Hãy bấm lựa chọn của đề xuất để xác nhận."

#: The question the chips of a stored proposal answer.
PROPOSAL_QUESTION = "Bạn muốn làm gì với phương án này?"


def _propose_goal_plan_handler(client, user_id: str):
    """Bind the goal plan tool to the service that reads its inputs (ADR 0018).

    It writes only the proposal row. Every figure the assistant may quote is
    in the result: the engine's review as it was stored, R, and the goal as
    the server read it or multiplied it.
    """

    async def handler(arguments: ProposeGoalPlanArgs) -> dict:
        from app.application.goal_plan import GoalPlanService
        from app.infrastructure.repositories.plan_balance import (
            SupabasePlanBalanceSource,
        )

        # The revision is read before any input, as for propose_rebalance.
        revision = SupabaseBudgetPlanRepository(client, user_id).finance_revision()
        # One moment for the plan, its allocation, E and the proposal's day.
        moment = current_moment()
        repository = SupabaseBudgetPlanRepository(client, user_id, clock=lambda: moment)
        service = GoalPlanService(
            repository,
            spending_source=SupabasePlanBalanceSource(
                client, user_id, clock=lambda: moment
            ),
            today=lambda: local_date(moment),
        )
        if arguments.goal_id is None:
            choice = _goal_choice_for(service, repository, arguments)
            if choice is not None:
                return choice
        preview = service.create_proposal(
            source_revision=revision,
            goal_id=arguments.goal_id,
            name=arguments.name,
            target_amount=arguments.amount,
            target_date=arguments.deadline,
            saved_previous_target=arguments.saved_previous_target,
        )
        return goal_plan_payload(preview)

    return handler


#: The question of the goal chips.
GOAL_QUESTION = "Bạn muốn lập kế hoạch cho mục tiêu nào?"

#: The question when a goal in progress already has the name the user gave.
DUPLICATE_GOAL_QUESTION = (
    "Bạn đã có mục tiêu cùng tên. Dùng mục tiêu có sẵn (giữ số tiền và hạn đã "
    "lưu) hay tạo mục tiêu mới?"
)

#: How many goal chips a question offers; "Tạo mục tiêu mới" is the fifth.
MAX_GOAL_CHIPS = MAX_QUESTION_OPTIONS - 1


def _goal_choice_for(service, repository, arguments) -> dict | None:
    """The goal chips a call without a goal id needs, or None to propose.

    The current plan is checked first, so a user without one is told to
    make a plan rather than asked to pick a goal. A call that names no goal
    offers the goals in progress; a new goal named like one of them offers
    that one or a new goal. After the user tapped "Tạo mục tiêu mới" no chip
    is offered again (ADR 0018).
    """
    if arguments.new_goal and arguments.name is not None:
        return None
    plan = service.current_plan()
    if arguments.name is None:
        goals = [] if arguments.new_goal else repository.goals_in_progress()
        return goal_choice(goals, plan)
    same = [
        goal
        for goal in repository.goals_in_progress()
        if same_goal_name(str(goal["name"]), arguments.name)
    ]
    return goal_choice(same, plan, duplicate=True) if same else None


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
        "questions": [
            {
                "question": DUPLICATE_GOAL_QUESTION if duplicate else GOAL_QUESTION,
                "multi_select": False,
                "options": options,
            }
        ],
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
    chips = (
        [
            {
                "proposal_id": str(stored.id),
                "option_id": option["option_id"],
                "action": option["action"],
                "label": option["label"],
                # Only an apply chip is evidence; postponing applies nothing.
                "answer": (
                    proposal_answer(
                        option["label"], str(stored.id), option["option_id"]
                    )
                    if option["action"] == "APPLY"
                    else option["label"]
                ),
            }
            for option in goal_plan_options(preview)
        ]
        if live
        else []
    )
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
        "proposal_id": str(stored.id) if stored is not None else None,
        "proposal_status": stored.status if stored is not None else None,
        "expires_at": stored.expires_at.isoformat() if stored is not None else None,
        "chips": chips,
        "questions": (
            [
                {
                    "question": goal_plan_caption(preview),
                    "multi_select": False,
                    "options": [
                        {
                            "label": chip["label"],
                            "amount": None,
                            "exclusive": False,
                            "answer": chip["answer"],
                        }
                        for chip in chips
                    ],
                }
            ]
            if chips
            else []
        ),
    }


def _confirm_goal_plan_handler(client, user_id: str):
    """Bind the goal confirm tool to the RPC that applies a stored goal plan.

    Nothing is read or computed here: the database checks the tap, the
    goal, the plan and the revision, recomputes the review and writes the
    plan, the goal and the event (ADR 0018). Its receipt is the result.
    """

    async def handler(arguments: ConfirmGoalPlanArgs) -> dict:
        if arguments.confirmation_message_id is None:
            raise TransactionError(422, CONFIRM_NEEDS_A_TAP)
        return SupabaseBudgetPlanRepository(client, user_id).confirm_goal_proposal(
            UUID(arguments.proposal_id),
            arguments.option_id,
            arguments.confirmation_message_id,
            _required_uuid(arguments.idempotency_key),
        )

    return handler


def _search_places_handler(places: PlacesSearch):
    """Bind the places tool to the configured place source."""

    async def handler(arguments: SearchNearbySimilarPlacesArgs) -> dict:
        if not places.available:
            return {
                "available": False,
                "places": [],
                "note": (
                    "Chưa cấu hình dịch vụ địa điểm. Mình vẫn có thể tư vấn dựa "
                    "trên kế hoạch của bạn."
                ),
            }
        try:
            suggestions = await places.search(
                query=arguments.query,
                latitude=arguments.latitude,
                longitude=arguments.longitude,
                radius_m=arguments.radius_m,
                max_price_level=arguments.max_price_level,
                min_rating=arguments.min_rating,
            )
        except Exception as error:  # noqa: BLE001 - reported to the model
            logger.info("Place search unavailable: %s", type(error).__name__)
            return {
                "available": False,
                "places": [],
                "note": "Không tìm được địa điểm gần đó lúc này.",
            }
        return {
            "available": True,
            "places": [item.model_dump(mode="json") for item in suggestions],
            "note": (
                "Google Places không cung cấp giá cụ thể, nên mình không khẳng "
                "định địa điểm nào rẻ hơn thực sự."
            ),
        }

    return handler


def _option_amount(option: QuestionOptionArgs) -> str | None:
    """Compute the figure behind a ratio option.

    The model proposes a ratio of a figure the user already gave; the
    multiplication happens here, so the number on the chip is computed
    deterministically and never typed by the model (ADR 0009).
    """
    if option.ratio is None or option.base_amount is None:
        return None
    return str(ratio_amount(option.base_amount, option.ratio))


def _ask_user_question_handler():
    """Bind the question tool to the echo of its own arguments.

    The question is not a computation: the tool only carries the questions
    and their options back so the client can render them as tappable chips.
    The user picks one and the answer arrives as the next message.
    """

    async def handler(arguments: AskUserQuestionArgs) -> dict:
        questions = []
        for question in arguments.questions:
            options = []
            for option in question.options:
                if option.months_ahead is not None:
                    # The model never writes a date: the chip's label and
                    # answer carry the one the server computed.
                    deadline = months_later(
                        local_date(current_moment()), option.months_ahead
                    )
                    options.append(
                        {
                            "label": deadline_label(option.months_ahead, deadline),
                            "amount": None,
                            "exclusive": False,
                            "answer": deadline_answer(deadline),
                        }
                    )
                    continue
                amount = _option_amount(option)
                options.append(
                    {
                        "label": option.label,
                        "amount": amount,
                        "exclusive": option.exclusive,
                        # The answer is what the client sends back when the
                        # user picks this option. A ratio option answers
                        # with the computed figure, not with the ratio.
                        "answer": amount if amount is not None else option.label,
                    }
                )
            questions.append(
                {
                    "question": question.question,
                    "multi_select": question.multi_select,
                    "options": options,
                }
            )
        return {"questions": questions}

    return handler


def _sum_amounts_handler():
    """Bind the addition tool to a plain sum of the picked amounts.

    The model adds up the amounts the user picked, never in its head: the
    sum is the deterministic answer the model then reads (ADR 0009).
    """

    async def handler(arguments: SumAmountsArgs) -> dict:
        total = sum(arguments.amounts, Decimal("0")).quantize(Decimal("0.01"))
        return {
            "amounts": [str(amount) for amount in arguments.amounts],
            "total": str(total),
        }

    return handler


def build_tool_registry(
    *, client, user_id: str, places: PlacesSearch
) -> ToolRegistry:
    """Build the registry with every tool bound to its service."""
    handlers = (
        ToolHandler(
            spec=ToolSpec(
                name="create_budget_plan",
                description=_CREATE_PLAN_DESCRIPTION,
                writes=True,
                input_model=CreateBudgetPlanArgs,
            ),
            handler=_create_budget_plan_handler(client, user_id),
        ),
        ToolHandler(
            spec=ToolSpec(
                name="simulate_purchase_impact",
                description=_IMPACT_DESCRIPTION,
                writes=False,
                input_model=SimulatePurchaseImpactArgs,
            ),
            handler=_simulate_purchase_impact_handler(client, user_id),
        ),
        ToolHandler(
            spec=ToolSpec(
                name="propose_rebalance",
                description=_PROPOSE_DESCRIPTION,
                writes=False,
                input_model=ProposeRebalanceArgs,
            ),
            handler=_propose_rebalance_handler(client, user_id),
        ),
        ToolHandler(
            spec=ToolSpec(
                name="search_nearby_similar_places",
                description=_PLACES_DESCRIPTION,
                writes=False,
                input_model=SearchNearbySimilarPlacesArgs,
            ),
            handler=_search_places_handler(places),
        ),
        ToolHandler(
            spec=ToolSpec(
                name="confirm_and_rebalance_budget",
                description=_REBALANCE_DESCRIPTION,
                writes=True,
                input_model=ConfirmRebalanceArgs,
            ),
            handler=_confirm_rebalance_handler(client, user_id),
        ),
        ToolHandler(
            spec=ToolSpec(
                name="ask_user_question",
                description=_ASK_DESCRIPTION,
                writes=False,
                input_model=AskUserQuestionArgs,
            ),
            handler=_ask_user_question_handler(),
        ),
        ToolHandler(
            spec=ToolSpec(
                name="sum_amounts",
                description=_SUM_DESCRIPTION,
                writes=False,
                input_model=SumAmountsArgs,
            ),
            handler=_sum_amounts_handler(),
        ),
        ToolHandler(
            spec=ToolSpec(
                name="propose_goal_plan",
                description=_GOAL_PROPOSE_DESCRIPTION,
                writes=False,
                input_model=ProposeGoalPlanArgs,
            ),
            handler=_propose_goal_plan_handler(client, user_id),
        ),
        ToolHandler(
            spec=ToolSpec(
                name="confirm_goal_plan",
                description=_GOAL_CONFIRM_DESCRIPTION,
                writes=True,
                input_model=ConfirmGoalPlanArgs,
            ),
            handler=_confirm_goal_plan_handler(client, user_id),
        ),
    )
    return ToolRegistry(handlers)


def build_chat_service(context) -> ChatService:
    """Build the chat service for the authenticated owner."""
    from app.infrastructure.ai.places.places_search import build_places_search
    from app.infrastructure.repositories.chat import SupabaseChatRepository

    places = build_places_search()
    registry = build_tool_registry(
        client=context.client,
        user_id=context.user_id,
        places=places,
    )
    model = GeminiChatModel()
    return ChatService(
        repository=SupabaseChatRepository(context.client, context.user_id),
        registry=registry,
        model=model,
        system_prompt=SYSTEM_PROMPT,
    )


def slot_payload(slots) -> dict:
    """Render the collected slots for the audit trail."""
    return slots.to_payload()


def group_ratios_payload(ratios: Sequence[str]) -> GroupRatios:
    """Build a group split from the configured names."""
    return GroupRatios()


def decimal_or_zero(value: Decimal | None) -> Decimal:
    """Return a usable decimal without inventing a figure."""
    return value if value is not None else Decimal("0")
