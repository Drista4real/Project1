"""Supabase persistence for conversations, their slots and their tool trace.

Every read and write is scoped to the authenticated owner. The agent may
append messages and store the slots it collected (ADR 0010); it never writes
generated finance data (ADR 0001).
"""

import logging
from datetime import UTC, datetime
from typing import Any

from postgrest.exceptions import APIError
from supabase import Client

from app.domain.chat import (
    CHOICE_TOOLS,
    BudgetSlots,
    ChatError,
    ChatMessage,
    ChatSession,
    Sender,
)
from app.domain.chat_questions import decode_questions, question_labels

logger = logging.getLogger(__name__)

_SLOT_COLUMNS = "budget_slots, budget_slots_updated_at"
_SESSION_COLUMNS = f"id, title, created_at, updated_at, {_SLOT_COLUMNS}"
_LEGACY_SESSION_COLUMNS = "id, title, created_at, updated_at"

#: The first user message of each listed session, embedded by PostgREST.
_PREVIEW_TABLE = "ai_chat_messages"
_PREVIEW_LENGTH = 80

_MESSAGE_COLUMNS = (
    "id, session_id, sender, content, tool_name, tool_args, tool_result, created_at"
)
_LEGACY_MESSAGE_COLUMNS = "id, session_id, sender, content, created_at"

#: PostgREST reports a missing column with 42703 and a missing relation with
#: PGRST204. Both mean the migration has not been applied yet.
_MISSING_COLUMN_CODES = {"42703", "PGRST204"}


def _is_missing_column(error: Exception) -> bool:
    """Report whether the database lacks a column the query asked for."""
    if not isinstance(error, APIError):
        return False
    return getattr(error, "code", None) in _MISSING_COLUMN_CODES


def _slots_from_record(record: dict[str, Any]) -> BudgetSlots:
    """Read the stored slots, dropping only the keys that cannot be read.

    A broken goal slot must not cost the user the plan inputs they gave, so
    each key is checked on its own when the whole payload does not validate.
    """
    raw = record.get("budget_slots")
    if not isinstance(raw, dict) or not raw:
        return BudgetSlots()
    try:
        return BudgetSlots.model_validate(raw)
    except ValueError:
        pass
    readable = {}
    for key, value in raw.items():
        try:
            BudgetSlots.model_validate({key: value})
        except ValueError:
            logger.warning("Dropped an unreadable chat slot")
            continue
        readable[key] = value
    try:
        return BudgetSlots.model_validate(readable)
    except ValueError:  # the keys are independent; kept for safety
        return BudgetSlots()


def _preview(messages: Any) -> str | None:
    """The first line of the first user message, cut to fit one list row."""
    if not isinstance(messages, list) or not messages:
        return None
    lines = str(messages[0].get("content") or "").strip().splitlines()
    line = lines[0].strip() if lines else ""
    if len(line) > _PREVIEW_LENGTH:
        line = line[: _PREVIEW_LENGTH - 1].rstrip() + "…"
    return line or None


def _message_from_row(row: dict[str, Any]) -> ChatMessage:
    """Restore the same message on insert and reload, including legacy labels."""
    name = row.get("tool_name")
    result = row.get("tool_result")
    questions = decode_questions(name, result)
    labels = question_labels(questions)
    if name in CHOICE_TOOLS and isinstance(result, dict) and result.get("options"):
        labels = tuple(str(option) for option in result["options"])
    return ChatMessage(
        id=int(row["id"]),
        session_id=int(row["session_id"]),
        sender=row["sender"],
        content=row.get("content") or "",
        tool_name=name,
        tool_args=row.get("tool_args"),
        tool_result=result,
        created_at=row.get("created_at"),
        options=labels,
        questions=questions,
    )


class SupabaseChatRepository:
    """Conversation persistence scoped to the owner."""

    def __init__(self, client: Client, user_id: str) -> None:
        self.client = client
        self.user_id = user_id

    def session(self, session_id: int) -> ChatSession:
        """Return one conversation owned by the authenticated user."""
        try:
            result = (
                self.client.table("ai_chat_sessions")
                .select(_SESSION_COLUMNS)
                .eq("user_id", self.user_id)
                .eq("id", session_id)
                .execute()
            )
        except APIError as error:
            if not _is_missing_column(error):
                raise
            result = (
                self.client.table("ai_chat_sessions")
                .select(_LEGACY_SESSION_COLUMNS)
                .eq("user_id", self.user_id)
                .eq("id", session_id)
                .execute()
            )
        if not result.data:
            raise ChatError(404, "Cuộc trò chuyện không tồn tại.")
        record = result.data[0]
        return ChatSession(
            id=int(record["id"]),
            title=record.get("title") or "Cuộc trò chuyện tư vấn",
            slots=_slots_from_record(record),
            created_at=record.get("created_at"),
            updated_at=record.get("updated_at"),
        )

    def list_sessions(self, limit: int, offset: int) -> dict:
        """List the conversations owned by the authenticated user.

        Each one carries the start of its first user message. The preview is
        a convenience: when it cannot be read the list is read without it.
        """
        attempts = (
            f"{_SESSION_COLUMNS}, {_PREVIEW_TABLE}(content)",
            _SESSION_COLUMNS,
            _LEGACY_SESSION_COLUMNS,
        )
        for index, columns in enumerate(attempts):
            query = (
                self.client.table("ai_chat_sessions")
                .select(columns, count="exact")
                .eq("user_id", self.user_id)
            )
            if index == 0:
                query = (
                    query.eq(f"{_PREVIEW_TABLE}.sender", "user")
                    .order("created_at", foreign_table=_PREVIEW_TABLE)
                    .limit(1, foreign_table=_PREVIEW_TABLE)
                )
            try:
                result = (
                    query.order("updated_at", desc=True)
                    .range(offset, offset + limit - 1)
                    .execute()
                )
                break
            except APIError as error:
                if index == 0:
                    logger.warning(
                        "Chat session previews are unavailable (%s)",
                        getattr(error, "code", None),
                    )
                    continue
                if not _is_missing_column(error) or index + 1 == len(attempts):
                    raise
        items = [
            ChatSession(
                id=int(record["id"]),
                title=record.get("title") or "Cuộc trò chuyện tư vấn",
                slots=_slots_from_record(record),
                created_at=record.get("created_at"),
                updated_at=record.get("updated_at"),
                preview=_preview(record.get(_PREVIEW_TABLE)),
            )
            for record in result.data
        ]
        return {
            "items": items,
            "total": result.count or 0,
            "limit": limit,
            "offset": offset,
        }

    def create_session(self, title: str) -> ChatSession:
        """Start a new conversation."""
        result = (
            self.client.table("ai_chat_sessions")
            .insert({"user_id": self.user_id, "title": title})
            .execute()
        )
        if not result.data:
            raise ChatError(503, "Không tạo được cuộc trò chuyện.")
        record = result.data[0]
        return ChatSession(
            id=int(record["id"]),
            title=record.get("title") or title,
            slots=BudgetSlots(),
            created_at=record.get("created_at"),
            updated_at=record.get("updated_at"),
        )

    def messages(self, session_id: int, limit: int) -> list[ChatMessage]:
        """Return the most recent messages of one conversation."""
        try:
            result = (
                self.client.table("ai_chat_messages")
                .select(_MESSAGE_COLUMNS)
                .eq("session_id", session_id)
                .order("created_at", desc=True)
                .limit(limit)
                .execute()
            )
        except APIError as error:
            if not _is_missing_column(error):
                raise
            result = (
                self.client.table("ai_chat_messages")
                .select(_LEGACY_MESSAGE_COLUMNS)
                .eq("session_id", session_id)
                .order("created_at", desc=True)
                .limit(limit)
                .execute()
            )
        return [_message_from_row(row) for row in reversed(result.data or [])]

    def append_message(
        self,
        session_id: int,
        sender: Sender,
        content: str,
        tool_name: str | None = None,
        tool_args: dict | None = None,
        tool_result: dict | None = None,
        model_name: str | None = None,
    ) -> ChatMessage:
        """Append one message, with its tool trace when there is one.

        An assistant message also names the model that answered (ADR 0010).
        """
        message: dict[str, Any] = {
            "session_id": session_id,
            "sender": sender,
            "content": content,
        }
        trace = {
            key: value
            for key, value in (
                ("tool_name", tool_name),
                ("tool_args", tool_args),
                ("tool_result", tool_result),
            )
            if value is not None
        }
        attempts = [{**message, **trace}]
        if model_name is not None and sender == "assistant":
            # The model column arrives with migration 202612090001 and the
            # trace with 202611010002. Before either, drop only what is
            # missing, so the conversation still works.
            attempts.insert(0, {**message, **trace, "model_name": model_name})
        attempts.append(message)
        for index, payload in enumerate(attempts):
            try:
                result = self.client.table("ai_chat_messages").insert(payload).execute()
                break
            except APIError as error:
                if not _is_missing_column(error) or index + 1 == len(attempts):
                    raise
        if not result.data:
            raise ChatError(503, "Không lưu được tin nhắn.")
        return _message_from_row(result.data[0])

    def save_slots(self, session_id: int, slots: BudgetSlots) -> None:
        """Store the collected slots on the conversation."""
        payload = slots.to_payload()
        try:
            self.client.table("ai_chat_sessions").update(
                {
                    "budget_slots": payload,
                    "budget_slots_updated_at": datetime.now(UTC).isoformat(),
                }
            ).eq("user_id", self.user_id).eq("id", session_id).execute()
        except APIError as error:
            if not _is_missing_column(error):
                raise
            # The slot columns arrive with migration 202611010002. Without
            # them the slots are dropped, so the assistant asks again.
            logger.warning(
                "Chat slots are not stored: migration 202611010002 is missing"
            )
