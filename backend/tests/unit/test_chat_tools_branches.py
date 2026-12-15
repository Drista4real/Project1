import pytest

from app.application.chat_tools import (
    ProposeGoalPlanArgs,
    QuestionArgs,
    QuestionOptionArgs,
    ToolRegistry,
    _clean_node,
    _inline_refs,
)
from app.domain.chat import MAX_QUESTION_OPTIONS


def test_stored_goal_may_omit_name_and_target_date():
    goal = ProposeGoalPlanArgs(goal_id=7, name=None, target_date=None)

    assert goal.name is None
    assert goal.target_date is None
    assert goal.deadline is None


def test_question_trim_keeps_the_first_choices_when_all_are_exclusive():
    options = [
        QuestionOptionArgs(label=str(index), exclusive=True)
        for index in range(MAX_QUESTION_OPTIONS + 1)
    ]

    question = QuestionArgs(question="Choose", options=options)

    assert [option.label for option in question.options] == [
        str(index) for index in range(MAX_QUESTION_OPTIONS)
    ]


def test_registry_rejects_an_incomplete_tool_set():
    with pytest.raises(ValueError, match="Missing tool handlers"):
        ToolRegistry([])


def test_inline_refs_leaves_an_unresolvable_reference_unchanged():
    node = {"$ref": "#/definitions/NotPresent"}

    assert _inline_refs(node) == node


def test_schema_helpers_leave_non_mapping_nodes_unchanged():
    node = ["string"]

    assert _inline_refs(node) is node
    assert _clean_node(node) is node


def test_clean_node_maps_both_exclusive_numeric_bounds():
    cleaned = _clean_node(
        {
            "type": "number",
            "exclusiveMinimum": 0,
            "exclusiveMaximum": 100,
        }
    )

    assert cleaned == {
        "type": "NUMBER",
        "minimum": 0,
        "maximum": 100,
    }
