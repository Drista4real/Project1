from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from app.domain.interfaces.classifier_interface import ClassificationResult
from app.domain.interfaces.transaction_parser_interface import TransactionDraft
from app.infrastructure.ai import transaction_parser as parser_module
from app.infrastructure.ai.transaction_parser import (
    BatchSuggestion,
    CategorySuggestion,
    NaturalTransactionParser,
    category_schema,
)


@pytest.mark.asyncio
async def test_local_classifier_label_maps_to_one_available_category(monkeypatch):
    class Classifier:
        def classify(self, text):
            return ClassificationResult("Ăn uống", 0.96)

    monkeypatch.setattr(parser_module, "local_classifier", lambda: Classifier())
    parser = NaturalTransactionParser(
        expense_categories=("Ăn uống và đi chợ",), allow_cloud=False
    )

    draft = await parser.parse("ăn trưa 50000 đồng")

    assert draft.category == "Ăn uống và đi chợ"
    assert draft.confidence == 0.96
    assert draft.source == "LOCAL"


@pytest.mark.asyncio
@pytest.mark.parametrize("confidence", [-0.1, 1.1])
async def test_invalid_local_confidence_is_not_used(monkeypatch, confidence):
    class Classifier:
        def classify(self, text):
            return ClassificationResult("Ăn uống", confidence)

    monkeypatch.setattr(parser_module, "local_classifier", lambda: Classifier())
    parser = NaturalTransactionParser(allow_cloud=False)

    draft = await parser.parse("ăn trưa 50000 đồng")

    assert draft.category is None
    assert draft.source == "UNAVAILABLE"
    assert draft.confidence == 0


@pytest.mark.asyncio
async def test_local_classification_failure_leaves_the_draft_for_review(monkeypatch):
    class Classifier:
        def classify(self, text):
            raise RuntimeError("classifier unavailable")

    monkeypatch.setattr(parser_module, "local_classifier", lambda: Classifier())
    parser = NaturalTransactionParser(allow_cloud=False)

    draft = await parser.parse("ăn trưa 50000 đồng")

    assert draft.amount == 50000
    assert draft.category is None
    assert draft.source == "UNAVAILABLE"
    assert any("chọn danh mục" in warning for warning in draft.warnings)


@pytest.mark.asyncio
async def test_missing_local_classifier_leaves_the_draft_for_review(monkeypatch):
    monkeypatch.setattr(parser_module, "local_classifier", lambda: None)
    parser = NaturalTransactionParser(allow_cloud=False)

    draft = await parser.parse("một khoản 50000 đồng")

    assert draft.category is None
    assert draft.source == "UNAVAILABLE"


@pytest.mark.asyncio
async def test_multiple_matching_category_labels_are_not_guessed(monkeypatch):
    class Classifier:
        def classify(self, text):
            return ClassificationResult("Ăn uống", 0.96)

    monkeypatch.setattr(parser_module, "local_classifier", lambda: Classifier())
    parser = NaturalTransactionParser(
        expense_categories=("Ăn uống", "Ăn uống gia đình"),
        allow_cloud=False,
    )

    draft = await parser.parse("một khoản 50000 đồng")

    assert draft.category is None
    assert draft.source == "UNAVAILABLE"


@pytest.mark.asyncio
async def test_income_uses_cloud_suggestion_when_available(monkeypatch):
    parser = NaturalTransactionParser(income_categories=("Khác",))
    parser._cloud_category = AsyncMock(
        return_value=CategorySuggestion(
            category="Khác", confidence=0.93, transaction_type="income"
        )
    )

    draft = await parser.parse("nhận lương 10000000 đồng")

    assert draft.transaction_type == "income"
    assert draft.category == "Khác"
    assert draft.source == "GEMINI"
    parser._cloud_category.assert_awaited_once()


@pytest.mark.asyncio
async def test_income_without_cloud_uses_local_rule_fallback():
    parser = NaturalTransactionParser(income_categories=("Lương",), allow_cloud=False)

    draft = await parser.parse("nhận lương 10000000 đồng")

    assert draft.category == "Lương"
    assert draft.confidence == 0.85
    assert draft.source == "RULES"


@pytest.mark.asyncio
async def test_parse_many_falls_back_to_one_draft_when_a_clause_has_no_amount():
    parser = NaturalTransactionParser(allow_cloud=False)

    drafts = await parser.parse_many("một khoản 50000 đồng; khoản chưa rõ")

    assert len(drafts) == 1
    assert drafts[0].amount == 50000


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "text",
    [
        "",
        "; ".join(f"item {index} 100 đồng" for index in range(6)),
    ],
)
async def test_parse_many_rejects_empty_or_oversized_batches(text):
    parser = NaturalTransactionParser(allow_cloud=False)

    with pytest.raises(ValueError, match="at most five"):
        await parser.parse_many(text)


@pytest.mark.asyncio
async def test_parse_many_ignores_out_of_scope_and_unknown_suggestions(monkeypatch):
    class Classifier:
        def classify(self, text):
            return ClassificationResult("unknown", 0.4)

    monkeypatch.setattr(parser_module, "local_classifier", lambda: Classifier())
    parser = NaturalTransactionParser(
        expense_categories=("Ăn uống", "Đi lại"),
        allow_cloud=True,
    )
    parser._cloud_batch = AsyncMock(
        return_value=[
            BatchSuggestion(
                index=4,
                category="Ăn uống",
                transaction_type="expense",
                confidence=0.9,
            ),
            BatchSuggestion(
                index=0,
                category="Unknown",
                transaction_type="expense",
                confidence=0.9,
            ),
            BatchSuggestion(
                index=1,
                category="Đi lại",
                transaction_type="expense",
                confidence=0.91,
            ),
        ]
    )

    drafts = await parser.parse_many("việc này 50000 đồng; việc kia 20000 đồng")

    assert drafts[0].category is None
    assert drafts[1].category == "Đi lại"
    assert drafts[1].source == "GEMINI"


def test_category_schema_uses_base_contract_without_available_names():
    assert category_schema(()) is CategorySuggestion


@pytest.mark.asyncio
async def test_income_draft_is_unchanged_when_no_income_categories_exist():
    parser = NaturalTransactionParser()
    draft = TransactionDraft(
        text="income",
        normalized_text="income",
        amount=100,
        transaction_type="income",
        category=None,
        confidence=0,
        source="UNAVAILABLE",
    )

    assert await parser._resolve_existing_draft(draft) is draft


@pytest.mark.asyncio
async def test_cloud_batch_returns_empty_when_no_categories_are_configured():
    parser = NaturalTransactionParser()

    assert await parser._cloud_batch((), []) == []


@pytest.mark.asyncio
@pytest.mark.parametrize("method_name", ["_cloud_batch", "_cloud_category"])
async def test_cloud_helpers_return_empty_when_client_is_not_configured(
    monkeypatch, method_name
):
    monkeypatch.setattr(parser_module, "create_client", lambda *args: None)
    parser = NaturalTransactionParser(expense_categories=("Ăn uống",))

    if method_name == "_cloud_batch":
        result = await parser._cloud_batch((), [])
    else:
        result = await parser._cloud_category("a transaction")

    assert result == ([] if method_name == "_cloud_batch" else None)


@pytest.mark.asyncio
async def test_cloud_category_uses_expense_default_and_releases_client(monkeypatch):
    client = SimpleNamespace(aio=SimpleNamespace(aclose=AsyncMock()))
    monkeypatch.setattr(parser_module, "create_client", lambda *args: client)
    monkeypatch.setattr(
        parser_module, "configured_input_model_name", lambda: "test-model"
    )
    monkeypatch.setattr(
        parser_module,
        "generate_structured",
        AsyncMock(
            return_value=CategorySuggestion(
                category="Ăn uống", confidence=0.82, transaction_type=None
            )
        ),
    )
    parser = NaturalTransactionParser(expense_categories=("Ăn uống",))

    suggestion = await parser._cloud_category("ăn uống")

    assert suggestion is not None
    assert suggestion.transaction_type == "expense"
    client.aio.aclose.assert_awaited_once()


@pytest.mark.asyncio
async def test_cloud_category_rejects_a_label_outside_the_selected_type(monkeypatch):
    client = SimpleNamespace(aio=SimpleNamespace(aclose=AsyncMock()))
    monkeypatch.setattr(parser_module, "create_client", lambda *args: client)
    monkeypatch.setattr(
        parser_module, "configured_input_model_name", lambda: "test-model"
    )
    monkeypatch.setattr(
        parser_module,
        "generate_structured",
        AsyncMock(
            return_value=CategorySuggestion(
                category="Ăn uống", confidence=0.9, transaction_type="expense"
            )
        ),
    )
    parser = NaturalTransactionParser(expense_categories=("Đi lại",))

    suggestion = await parser._cloud_category("taxi")

    assert suggestion is None
    client.aio.aclose.assert_awaited_once()
