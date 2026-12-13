"""What a goal may cost, from Grounding with Google Search (ADR 0018).

The tool sends its own Gemini request with only the `google_search` tool, no
function declarations (option A). The answer is kept as it came: no price is
parsed out of it, so the user reads it with its Search Suggestions and types
the goal amount. An amount of money in a part of the answer that no support
ties to a web source withholds the whole answer.

Grounding is off unless `GEMINI_GROUNDING_ENABLED` says otherwise; tests and
demos inject `FakeGoalCostSearch`.
"""

import logging
import re
from collections.abc import Callable
from datetime import datetime
from typing import Any
from urllib.parse import urlsplit

from app.domain.budget_plan import current_moment
from app.domain.chat import (
    GoalCostEstimate,
    GoalCostUnavailable,
    GroundedSource,
    money_spans,
)
from app.infrastructure.ai.chat.gemini_chat import (
    AllModelsFailed,
    _may_fall_back,
    _quota_error,
    generate_with_fallback,
)
from app.infrastructure.ai.cloud_vlm._common import configured_value
from app.infrastructure.ai.cloud_vlm._gemini import (
    configured_fallback_model_name,
    configured_model_name,
    create_client,
)

logger = logging.getLogger(__name__)

#: Off by default. Switch it on only after both gates of ADR 0018 are passed
#: (the API plan allows grounding, its terms are checked) AND the client
#: renders `search_entry_point` (Search Suggestions) as Google requires.
GROUNDING_FLAG = "GEMINI_GROUNDING_ENABLED"


def grounding_enabled() -> bool:
    """Whether grounding was switched on explicitly; anything else is off."""
    value = (configured_value(GROUNDING_FLAG) or "").strip().lower()
    return value in {"1", "true", "yes"}


_HOST = re.compile(r"[a-z0-9-]+(?:\.[a-z0-9-]+)*")


def _web_url(chunk: Any) -> str | None:
    """The http(s) URL of a web chunk; any other chunk is no source."""
    web = getattr(chunk, "web", None)
    uri = (getattr(web, "uri", None) or "").strip()
    try:
        parts = urlsplit(uri)
        host, _ = parts.hostname, parts.port
    except ValueError:  # a malformed URL is no source, not a failure
        return None
    if parts.scheme not in ("http", "https") or not host:
        return None
    return uri if _HOST.fullmatch(host) else None


def _offset_span(text: str, segment: Any, single_part: bool) -> tuple[int, int] | None:
    """The character span of a segment's UTF-8 byte offsets, if they apply.

    Offsets count within one part, so they are read when the answer shows
    one part only, and an offset inside a character is no offset. The API
    leaves out a start of 0.
    """
    raw = text.encode("utf-8")
    first, last = segment.start_index or 0, segment.end_index
    if not single_part or last is None:
        return None
    if not 0 <= first < last <= len(raw):
        return None
    if any(i < len(raw) and raw[i] & 0xC0 == 0x80 for i in (first, last)):
        return None
    return (len(raw[:first].decode("utf-8")), len(raw[:last].decode("utf-8")))


def _segment_spans(text: str, segment: Any, shown: list[int]) -> list[tuple[int, int]]:
    """The character span of the answer a support's segment covers.

    Its offsets win when they hold its text. Otherwise its text is looked up,
    and a text that appears more than once covers nothing: which occurrence
    the support meant is unknown.
    """
    # A segment names its part (0 when left out); a part not shown covers nothing.
    if segment is None or (segment.part_index or 0) not in shown:
        return []
    by_offset = _offset_span(text, segment, len(shown) == 1)
    if not segment.text:
        return [by_offset] if by_offset else []
    if by_offset and text[by_offset[0] : by_offset[1]] == segment.text:
        return [by_offset]
    first = text.find(segment.text)
    if first < 0 or text.find(segment.text, first + 1) >= 0:
        return []
    return [(first, first + len(segment.text))]


def _merged(spans: list[tuple[int, int]]) -> list[tuple[int, int]]:
    """Join spans that touch or overlap, so a split amount stays covered."""
    merged: list[tuple[int, int]] = []
    for low, high in sorted(spans):
        if merged and low <= merged[-1][1]:
            merged[-1] = (merged[-1][0], max(merged[-1][1], high))
        else:
            merged.append((low, high))
    return merged


def estimate_from_response(response: Any, fetched_at: datetime) -> GoalCostEstimate:
    """Keep a grounded answer as it came, or refuse it as a whole.

    Raises `GoalCostUnavailable` when the answer is empty or cut short, has
    no support pointing to a web source, or names an amount of money outside
    every supported segment.
    """
    candidate = next(iter(response.candidates or ()), None)
    if candidate is None:
        raise GoalCostUnavailable("empty")
    finish = getattr(candidate, "finish_reason", None)
    if getattr(finish, "value", finish) != "STOP":
        raise GoalCostUnavailable("incomplete")
    content = getattr(candidate, "content", None)
    every_part = list(getattr(content, "parts", None) or ())
    # The indices of the parts shown, as the API counts them.
    shown = [i for i, part in enumerate(every_part) if part.text and not part.thought]
    text = "".join(every_part[i].text for i in shown)
    if not text.strip():
        raise GoalCostUnavailable("empty")
    metadata = candidate.grounding_metadata
    chunks = list(getattr(metadata, "grounding_chunks", None) or ())
    covered: list[tuple[int, int]] = []
    cited: list[int] = []
    for support in getattr(metadata, "grounding_supports", None) or ():
        valid = [
            index
            for index in support.grounding_chunk_indices or ()
            if 0 <= index < len(chunks) and _web_url(chunks[index])
        ]
        spans = _segment_spans(text, support.segment, shown) if valid else []
        if not spans:
            continue
        covered.extend(spans)
        cited.extend(index for index in valid if index not in cited)
    if not cited:
        raise GoalCostUnavailable("no_sources")
    covered = _merged(covered)
    for start, end in money_spans(text):
        if not any(low <= start and end <= high for low, high in covered):
            raise GoalCostUnavailable("unsourced_amount")
    sources: dict[str, GroundedSource] = {}
    for index in cited:
        url = _web_url(chunks[index]) or ""
        title = (chunks[index].web.title or "").strip()
        sources.setdefault(url, GroundedSource(url=url, title=title))
    entry = getattr(metadata, "search_entry_point", None)
    suggestions = getattr(entry, "rendered_content", None)
    if not (suggestions or "").strip():
        # Google requires Search Suggestions to be shown with the result.
        raise GoalCostUnavailable("no_search_suggestions")
    return GoalCostEstimate(
        text=text,
        search_entry_point=suggestions,
        sources=tuple(sources.values()),
        fetched_at=fetched_at,
    )


def _grounding_may_fall_back(error: Exception) -> bool:
    """A grounding 429 is final: the daily grounding cap is per project."""
    return _quota_error(error) is None and _may_fall_back(error)


class GeminiGoalCostSearch:
    """Ask Gemini with Google Search grounding, in a request of its own."""

    def __init__(
        self,
        *,
        client: Any = None,
        enabled: bool | None = None,
        model_name: str | None = None,
        fallback_model_name: str | None = None,
        timeout_seconds: float = 20.0,
        clock: Callable[[], datetime] = current_moment,
    ) -> None:
        """Read the flag and the models; no client is made while it is off."""
        self._enabled = grounding_enabled() if enabled is None else enabled
        if client is None and self._enabled:
            client = create_client(None, None, timeout_seconds)
        self._client = client
        self.model_name = model_name or configured_model_name()
        self.fallback_model_name = (
            fallback_model_name or configured_fallback_model_name()
        )
        self.timeout_seconds = timeout_seconds
        self._clock = clock

    @property
    def available(self) -> bool:
        """True only with the flag on and a client to send with."""
        return self._enabled and self._client is not None

    async def estimate(self, query: str) -> GoalCostEstimate:
        """Search once; a 429 on the first model does not try the second."""
        if not self.available:
            raise GoalCostUnavailable("not_configured")
        from google.genai import types

        config = types.GenerateContentConfig(
            tools=[types.Tool(google_search=types.GoogleSearch())]
        )
        try:
            response, _ = await generate_with_fallback(
                self._client,
                models=(self.model_name, self.fallback_model_name),
                contents=query,
                config=config,
                timeout_seconds=self.timeout_seconds,
                may_fall_back=_grounding_may_fall_back,
            )
        except AllModelsFailed as failure:
            quota = any(_quota_error(error) is not None for error in failure.errors)
            # The failure names error classes and codes only, never the query.
            logger.warning("Goal cost search failed: %s", failure)
            raise GoalCostUnavailable("quota" if quota else "failed") from failure
        return estimate_from_response(response, self._clock())


#: The fake's answer: one priced sentence with its source.
_FAKE_TEXT = "Vé xe khách khoảng 300.000đ/người mỗi chiều (dữ liệu mẫu)."
FAKE_RESPONSE: dict = {
    "candidates": [
        {
            "content": {"role": "model", "parts": [{"text": _FAKE_TEXT}]},
            "finishReason": "STOP",
            "groundingMetadata": {
                "searchEntryPoint": {"renderedContent": "<div>gợi ý mẫu</div>"},
                "groundingChunks": [
                    {"web": {"uri": "https://example.vn/mau", "title": "example.vn"}}
                ],
                "groundingSupports": [
                    {"segment": {"text": _FAKE_TEXT}, "groundingChunkIndices": [0]}
                ],
            },
        }
    ]
}


class FakeGoalCostSearch:
    """A fixed grounded answer for tests and demos; it records each query."""

    def __init__(
        self,
        *,
        response: dict | None = None,
        error: Exception | None = None,
        available: bool = True,
        clock: Callable[[], datetime] = current_moment,
    ) -> None:
        self.queries: list[str] = []
        self._response = response or FAKE_RESPONSE
        self._error = error
        self._available = available
        self._clock = clock

    @property
    def available(self) -> bool:
        """As configured by the test."""
        return self._available

    async def estimate(self, query: str) -> GoalCostEstimate:
        """Return the fixed answer through the same filter as the real one."""
        self.queries.append(query)
        if self._error is not None:
            raise self._error
        from google.genai import types

        response = types.GenerateContentResponse.model_validate(self._response)
        return estimate_from_response(response, self._clock())


def build_goal_cost_search() -> GeminiGoalCostSearch:
    """Build the chat adapter, which stays off unless the flag is set."""
    return GeminiGoalCostSearch()
