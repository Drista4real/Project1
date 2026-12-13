"""Tests for the chat repository's fallback when a migration is missing.

The slot columns and the tool trace arrive with migration 202611010002.
Until it is applied the conversation must still work: only the collected
slots and the audit trail are unavailable.
"""

from unittest.mock import Mock

import pytest
from postgrest.exceptions import APIError

from app.domain.chat import ChatError
from app.infrastructure.repositories.chat import SupabaseChatRepository


def _missing_column_error() -> APIError:
    """The error PostgREST raises for a column that does not exist."""
    return APIError(
        {
            "code": "42703",
            "message": "column ai_chat_messages.tool_name does not exist",
        }
    )


class _Query:
    """A chainable PostgREST query double."""

    def __init__(self, result=None, error=None):
        self.result = result
        self.error = error
        self.selected: list[str] = []
        self.inserted: list[dict] = []
        self.updates: list[dict] = []
        self.filters: list[tuple] = []

    def select(self, columns, **kwargs):
        self.selected.append(columns)
        return self

    def eq(self, *args, **kwargs):
        self.filters.append(args)
        return self

    def order(self, *args, **kwargs):
        return self

    def range(self, *args, **kwargs):
        return self

    def limit(self, *args, **kwargs):
        return self

    def insert(self, payload):
        self.inserted.append(payload)
        return self

    def update(self, payload):
        self.updates.append(payload)
        return self

    def execute(self):
        if self.error is not None:
            error = self.error
            self.error = None
            raise error
        return self.result


class _Client:
    """A Supabase client double that hands out prepared queries."""

    def __init__(self, queries):
        self.queries = list(queries)
        self.requested: list[str] = []

    def table(self, name):
        self.requested.append(name)
        return self.queries.pop(0)


def _result(data):
    result = Mock()
    result.data = data
    result.count = len(data)
    return result


class TestMissingMigration:
    """The repository degrades instead of failing."""

    def setup_method(self):
        self.user_id = "user-1"

    def test_the_session_is_read_without_the_slot_columns(self):
        query = _Query(
            error=_missing_column_error(),
            result=_result([{"id": 1, "title": "Test"}]),
        )
        client = _Client([query, query])
        repository = SupabaseChatRepository(client, self.user_id)

        session = repository.session(1)

        assert session.id == 1
        assert session.slots.total_income is None
        # The first read asked for the slots, the second did not.
        assert "budget_slots" in query.selected[0]
        assert "budget_slots" not in query.selected[1]

    def test_the_messages_are_read_without_the_tool_trace(self):
        query = _Query(
            error=_missing_column_error(),
            result=_result(
                [{"id": 5, "session_id": 1, "sender": "user", "content": "Hi"}]
            ),
        )
        client = _Client([query, query])
        repository = SupabaseChatRepository(client, self.user_id)

        messages = repository.messages(1, 50)

        assert len(messages) == 1
        assert messages[0].content == "Hi"
        assert messages[0].tool_name is None

    def test_a_message_is_stored_without_the_tool_trace(self):
        query = _Query(
            error=_missing_column_error(),
            result=_result(
                [{"id": 6, "session_id": 1, "sender": "user", "content": "Hi"}]
            ),
        )
        client = _Client([query, query])
        repository = SupabaseChatRepository(client, self.user_id)

        message = repository.append_message(1, "user", "Hi")

        assert message.id == 6
        # The first insert carried the trace, the second only the message.
        assert "tool_name" not in query.inserted[0]
        assert "tool_name" not in query.inserted[1]

    def test_the_slots_are_dropped_instead_of_failing(self):
        query = _Query(error=_missing_column_error())
        client = _Client([query])
        repository = SupabaseChatRepository(client, self.user_id)

        from app.domain.chat import BudgetSlots

        repository.save_slots(1, BudgetSlots(total_income="1000"))

    def test_another_database_error_is_not_swallowed(self):
        query = _Query(error=APIError({"code": "42501", "message": "denied"}))
        client = _Client([query])
        repository = SupabaseChatRepository(client, self.user_id)

        with pytest.raises(APIError):
            repository.messages(1, 50)


def _missing(column: str) -> APIError:
    """The error PostgREST raises when an insert names an unknown column."""
    return APIError(
        {
            "code": "PGRST204",
            "message": f"Could not find the '{column}' column of 'ai_chat_messages'",
        }
    )


class _InsertQuery(_Query):
    """An insert that fails while the payload names a column not yet there."""

    def __init__(self, missing: tuple[str, ...], result):
        super().__init__(result=result)
        self.missing = missing

    def execute(self):
        payload = self.inserted[-1]
        for column in self.missing:
            if column in payload:
                raise _missing(column)
        return self.result


_TRACE = {
    "tool_name": "simulate_purchase_impact",
    "tool_args": {"price": "100000"},
    "tool_result": {"level": "SAFE"},
}
_STORED = [{"id": 9, "session_id": 1, "sender": "assistant", "content": "Ok"}]


class TestModelName:
    """The model that answered is stored on the assistant's message only."""

    def _store(self, missing: tuple[str, ...], sender: str = "assistant"):
        query = _InsertQuery(missing, _result(_STORED))
        repository = SupabaseChatRepository(_Client([query, query, query]), "user-1")
        message = repository.append_message(
            1, sender, "Ok", model_name="gemini-3.6-flash", **_TRACE
        )
        return message, query.inserted

    def test_the_assistant_message_carries_the_model_and_the_trace(self):
        message, inserted = self._store(missing=())

        assert message.id == 9
        assert len(inserted) == 1
        assert inserted[0]["model_name"] == "gemini-3.6-flash"
        assert inserted[0]["tool_name"] == "simulate_purchase_impact"

    def test_a_user_message_never_carries_a_model(self):
        _, inserted = self._store(missing=(), sender="user")

        assert "model_name" not in inserted[0]

    def test_no_model_means_no_model_column(self):
        query = _InsertQuery(("model_name",), _result(_STORED))
        repository = SupabaseChatRepository(_Client([query]), "user-1")

        repository.append_message(1, "assistant", "Ok", **_TRACE)

        assert len(query.inserted) == 1
        assert "model_name" not in query.inserted[0]

    def test_without_the_model_column_the_trace_is_still_stored(self):
        """Deployed before 202612090001: only the model is dropped."""
        message, inserted = self._store(missing=("model_name",))

        assert message.id == 9
        assert len(inserted) == 2
        assert "model_name" in inserted[0]
        assert "model_name" not in inserted[1]
        assert inserted[1]["tool_name"] == "simulate_purchase_impact"
        assert inserted[1]["tool_result"] == {"level": "SAFE"}

    def test_without_any_new_column_the_message_is_still_stored(self):
        """Deployed before 202611010002: the model and the trace are dropped."""
        message, inserted = self._store(
            missing=("model_name", "tool_name", "tool_args", "tool_result")
        )

        assert message.id == 9
        assert len(inserted) == 3
        assert inserted[2] == {"session_id": 1, "sender": "assistant", "content": "Ok"}

    def test_another_database_error_is_not_swallowed(self):
        query = _Query(error=APIError({"code": "42501", "message": "denied"}))
        repository = SupabaseChatRepository(_Client([query]), "user-1")

        with pytest.raises(APIError):
            repository.append_message(
                1, "assistant", "Ok", model_name="gemini-3.6-flash", **_TRACE
            )

        assert len(query.inserted) == 1


class TestQuestionBatchRestore:
    """A batch of questions comes back from the tool trace."""

    def setup_method(self):
        self.user_id = "user-1"

    def test_insert_and_reload_keep_legacy_labels_and_zero_amount(self):
        result = {
            "options": ["Old label"],
            "questions": [
                None,
                {"question": "Skip", "options": [{}]},
                {
                    "question": " 1) Tiết kiệm?",
                    "options": [{"label": "Không", "amount": 0}, None],
                },
            ],
        }
        row = {
            "id": 6,
            "session_id": 1,
            "sender": "assistant",
            "content": "Chọn",
            "tool_name": "ask_user_question",
            "tool_result": result,
        }
        client = _Client([_Query(result=_result([row])) for _ in range(2)])
        repo = SupabaseChatRepository(client, self.user_id)
        saved = repo.append_message(
            1, "assistant", "Chọn", tool_name="ask_user_question", tool_result=result
        )
        assert saved == repo.messages(1, 1)[0]
        assert saved.options == ("Old label",)
        (question,) = saved.questions
        assert question.question == "Tiết kiệm?"
        (option,) = question.options
        assert option.amount == "0"
        assert option.answer == "Không"

    def test_the_questions_are_restored_from_the_tool_trace(self):
        query = _Query(
            result=_result(
                [
                    {
                        "id": 5,
                        "session_id": 1,
                        "sender": "assistant",
                        "content": "Hai cau hoi",
                        "tool_name": "ask_user_question",
                        "tool_result": {
                            "questions": [
                                {
                                    "question": "Chi phi co dinh?",
                                    "multi_select": True,
                                    "options": [
                                        {"label": "An uong", "answer": "An uong"},
                                        {
                                            "label": "Khong co",
                                            "exclusive": True,
                                            "answer": "Khong co",
                                        },
                                    ],
                                },
                                {
                                    "question": "An uong bao nhieu?",
                                    "options": [
                                        {
                                            "label": "40%",
                                            "amount": "200000.00",
                                            "answer": "200000.00",
                                        }
                                    ],
                                },
                            ]
                        },
                    }
                ]
            )
        )
        client = _Client([query])
        repository = SupabaseChatRepository(client, self.user_id)

        messages = repository.messages(1, 50)

        assert len(messages[0].questions) == 2
        assert messages[0].questions[0].multi_select is True
        assert messages[0].questions[0].options[1].exclusive is True
        assert messages[0].questions[1].options[0].amount == "200000.00"

    def test_a_message_without_a_batch_has_no_questions(self):
        query = _Query(
            result=_result(
                [{"id": 6, "session_id": 1, "sender": "user", "content": "Hi"}]
            )
        )
        client = _Client([query])
        repository = SupabaseChatRepository(client, self.user_id)

        messages = repository.messages(1, 50)

        assert messages[0].questions == ()


class TestWalletChipsRestore:
    """The wallet chips of a budget tool come back with the conversation."""

    def test_the_wallet_chips_are_restored_from_the_tool_trace(self):
        query = _Query(
            result=_result(
                [
                    {
                        "id": 7,
                        "session_id": 1,
                        "sender": "assistant",
                        "content": "Bạn chọn ví nhé",
                        "tool_name": "propose_rebalance",
                        "tool_result": {
                            "needs_account": True,
                            "questions": [
                                {
                                    "question": "Bạn trả bằng ví nào?",
                                    "multi_select": False,
                                    "options": [
                                        {
                                            "label": "Tiền mặt",
                                            "answer": "Dùng ví Tiền mặt (mã ví 7)",
                                        }
                                    ],
                                }
                            ],
                        },
                    }
                ]
            )
        )
        repository = SupabaseChatRepository(_Client([query]), "user-1")

        messages = repository.messages(1, 50)

        (question,) = messages[0].questions
        assert question.options[0].answer == "Dùng ví Tiền mặt (mã ví 7)"
        assert messages[0].options == ("Tiền mặt",)


class TestSessionList:
    """The list of conversations, each with a line that tells it apart."""

    def _row(self, session_id, messages):
        return {
            "id": session_id,
            "title": "Cuộc trò chuyện tư vấn",
            "updated_at": "2026-12-13T02:00:00+00:00",
            "ai_chat_messages": messages,
        }

    def test_each_session_carries_its_first_user_message(self):
        query = _Query(
            result=_result(
                [
                    self._row(7, [{"content": "Mình muốn mua xe máy\ntrong 6 tháng"}]),
                    self._row(3, []),
                ]
            )
        )
        repository = SupabaseChatRepository(_Client([query]), "user-1")

        page = repository.list_sessions(20, 0)

        assert [item.id for item in page["items"]] == [7, 3]
        assert page["items"][0].preview == "Mình muốn mua xe máy"
        assert page["items"][1].preview is None
        assert "ai_chat_messages(content)" in query.selected[0]
        assert ("ai_chat_messages.sender", "user") in query.filters

    def test_a_long_first_message_is_cut(self):
        query = _Query(result=_result([self._row(1, [{"content": "a" * 200}])]))
        repository = SupabaseChatRepository(_Client([query]), "user-1")

        preview = repository.list_sessions(20, 0)["items"][0].preview

        assert len(preview) <= 80
        assert preview.endswith("…")

    def test_the_list_still_works_when_the_preview_cannot_be_read(self):
        query = _Query(
            error=APIError({"code": "PGRST200", "message": "no relationship"}),
            result=_result([{"id": 1, "title": "Test"}]),
        )
        repository = SupabaseChatRepository(_Client([query, query]), "user-1")

        page = repository.list_sessions(20, 0)

        assert page["items"][0].id == 1
        assert page["items"][0].preview is None
        assert "ai_chat_messages" not in query.selected[1]


class TestOwnerScope:
    """Only the signed-in user's conversations are listed or opened."""

    def test_the_list_is_filtered_by_owner(self):
        query = _Query(result=_result([]))
        repository = SupabaseChatRepository(_Client([query]), "user-1")

        repository.list_sessions(20, 0)

        assert ("user_id", "user-1") in query.filters

    def test_one_session_is_filtered_by_owner(self):
        query = _Query(result=_result([{"id": 9, "title": "Test"}]))
        repository = SupabaseChatRepository(_Client([query]), "user-1")

        repository.session(9)

        assert ("user_id", "user-1") in query.filters
        assert ("id", 9) in query.filters

    def test_another_users_session_is_not_found(self):
        # The owner filter leaves no row for a session of someone else.
        query = _Query(result=_result([]))
        repository = SupabaseChatRepository(_Client([query]), "user-1")

        with pytest.raises(ChatError) as error:
            repository.session(9)

        assert error.value.status == 404
