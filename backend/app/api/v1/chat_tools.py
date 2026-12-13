"""Composition root for the assistant's tools.

Each tool is bound here to the deterministic service that implements it. The
handlers never compute money themselves: they translate validated arguments
into a service call and render the result as plain JSON (ADR 0009).
"""

import logging
import traceback
from datetime import date
from decimal import Decimal
from uuid import UUID

from app.api.v1.chat_proposals import (
    goal_choice,
    goal_plan_payload,
    proposal_payload,
    wallet_choice,
)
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
    EstimateGoalCostArgs,
    ProposeGoalPlanArgs,
    ProposeRebalanceArgs,
    QuestionOptionArgs,
    SearchNearbySimilarPlacesArgs,
    SimulatePurchaseImpactArgs,
    SumAmountsArgs,
    ToolHandler,
    ToolRegistry,
    ToolSpec,
    goal_cost_query,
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
    GoalCostSearch,
    GoalCostUnavailable,
    PlacesSearch,
    deadline_answer,
    deadline_label,
    months_later,
    same_goal_name,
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

_GOAL_COST_DESCRIPTION = (
    "Tìm giá tham khảo trên Google cho một chuyến đi người dùng muốn để dành: "
    "nơi đến, số người, số đêm và tháng đi, đúng như người dùng đã nói. Chỉ "
    "đọc; máy chủ tự trả lời kết quả. Không đưa tên, số dư, thu nhập hay "
    "email vào. Kết quả không phải số tiền mục tiêu: người dùng tự gõ số."
)

_PLACES_DESCRIPTION = (
    "Tìm các địa điểm gần người dùng tương đương với món họ đang hỏi, lọc "
    "theo đánh giá, mức giá và trạng thái đang mở cửa."
)

_REBALANCE_DESCRIPTION = (
    "Áp dụng một phương án đã lưu của propose_rebalance: ghi khoản mua và chia "
    "lại hạn mức những ngày còn lại. Chỉ gọi khi tin nhắn mới nhất của người "
    'dùng là lựa chọn họ vừa bấm trên chip áp dụng (có "mã đề xuất '
    '<proposal_id>/<option_id>"); chép đúng proposal_id và option_id từ đó. '
    'Không gọi khi người dùng chỉ nói dự định mua hay "mua luôn": hãy gọi '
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
    '(có "mã đề xuất <proposal_id>/<option_id>"); chép đúng proposal_id và '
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


def _plan_sources(client, user_id: str):
    """Read the plan and its spending at one instant, even across midnight."""
    from app.infrastructure.repositories.plan_balance import SupabasePlanBalanceSource

    moment = current_moment()
    repository = SupabaseBudgetPlanRepository(client, user_id, clock=lambda: moment)
    balance = SupabasePlanBalanceSource(client, user_id, clock=lambda: moment)
    return repository, balance, local_date(moment)


def _simulate_purchase_impact_handler(client, user_id: str):
    """Bind the purchase simulation tool to the impact service."""

    async def handler(arguments: SimulatePurchaseImpactArgs) -> dict:
        from app.application.budget_plan import PurchaseImpactService

        repository, balance, today = _plan_sources(client, user_id)
        plan = _current_plan(repository, today)
        service = PurchaseImpactService(
            repository,
            balance_source=balance,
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

        # The revision is read first. E has no created_at bound: it holds
        # every committed expense inside its window, whatever the database
        # stamped. A write committed before the function locks the revision
        # row raised the revision, so the function answers PT409; a write
        # that reaches its trigger after that lock leaves a proposal that is
        # stale once it commits, and the confirmation must refuse it by
        # revision (ADR 0013).
        revision = SupabaseBudgetPlanRepository(client, user_id).finance_revision()
        repository, balance, today = _plan_sources(client, user_id)
        plan = _current_plan(repository, today)
        service = BudgetPlanService(
            repository,
            balance_source=balance,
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


def _propose_goal_plan_handler(client, user_id: str):
    """Bind the goal plan tool to the service that reads its inputs (ADR 0018).

    It writes only the proposal row. Every figure the assistant may quote is
    in the result: the engine's review as it was stored, R, and the goal as
    the server read it or multiplied it.
    """

    async def handler(arguments: ProposeGoalPlanArgs) -> dict:
        from app.application.goal_plan import GoalPlanService

        # The revision is read before any input, as for propose_rebalance.
        revision = SupabaseBudgetPlanRepository(client, user_id).finance_revision()
        repository, balance, today = _plan_sources(client, user_id)
        service = GoalPlanService(
            repository,
            spending_source=balance,
            today=lambda: today,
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


class _NoGoalCostSearch:
    """The goal cost source of a registry built without one: always off."""

    available = False

    async def estimate(self, query: str):  # pragma: no cover - never called
        raise GoalCostUnavailable("not_configured")


def _estimate_goal_cost_handler(search: GoalCostSearch):
    """Bind the goal cost tool to the grounded search (ADR 0018).

    The query is the server's template over the checked arguments. Off,
    failed or without a source, the tool says so and the user types the
    amount, as the places tool does without a key.
    """

    async def handler(arguments: EstimateGoalCostArgs) -> dict:
        if not search.available:
            return {"available": False, "reason": "not_configured"}
        try:
            estimate = await search.estimate(goal_cost_query(arguments))
        except GoalCostUnavailable as error:
            # A fixed reason: a filter that withholds everything shows here.
            logger.info("Goal cost estimate withheld: %s", error.reason)
            return {"available": False, "reason": error.reason}
        except Exception as error:  # noqa: BLE001 - the user types the amount
            # Where, not what: the message may hold the query or the answer.
            frame = traceback.extract_tb(error.__traceback__)[-1:]
            where = f"{frame[0].filename}:{frame[0].lineno}" if frame else "?"
            logger.warning(
                "Goal cost search failed: %s at %s", type(error).__name__, where
            )
            return {"available": False, "reason": "failed"}
        return {"available": True, **estimate.model_dump(mode="json")}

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
    *,
    client,
    user_id: str,
    places: PlacesSearch,
    goal_cost: GoalCostSearch | None = None,
) -> ToolRegistry:
    """Build the registry with every tool bound to its service.

    Without a goal cost source the estimate tool reports itself unavailable.
    """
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
        ToolHandler(
            spec=ToolSpec(
                name="estimate_goal_cost",
                description=_GOAL_COST_DESCRIPTION,
                writes=False,
                input_model=EstimateGoalCostArgs,
            ),
            handler=_estimate_goal_cost_handler(goal_cost or _NoGoalCostSearch()),
        ),
    )
    return ToolRegistry(handlers)


def goal_cost_search_or_off() -> GoalCostSearch:
    """The grounded search, or one that is off when it cannot be built.

    The rest of the chat must not fail with it.
    """
    from app.infrastructure.ai.grounding.goal_cost import build_goal_cost_search

    try:
        return build_goal_cost_search()
    except Exception as error:  # noqa: BLE001 - the user types the amount
        logger.warning("Goal cost search unavailable: %s", type(error).__name__)
        return _NoGoalCostSearch()


def build_chat_service(context) -> ChatService:
    """Build the chat service for the authenticated owner."""
    from app.infrastructure.ai.places.places_search import build_places_search
    from app.infrastructure.repositories.chat import SupabaseChatRepository

    places = build_places_search()
    registry = build_tool_registry(
        client=context.client,
        user_id=context.user_id,
        places=places,
        goal_cost=goal_cost_search_or_off(),
    )
    model = GeminiChatModel()
    return ChatService(
        repository=SupabaseChatRepository(context.client, context.user_id),
        registry=registry,
        model=model,
        system_prompt=SYSTEM_PROMPT,
    )
