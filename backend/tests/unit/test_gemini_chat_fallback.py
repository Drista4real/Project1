"""The chat falls back to a second Gemini model when the first is down.

A busy, missing or slow primary model is retried once on the fallback model
with the same text prompt. A request the provider refused on its merits (a
bad request, a bad key) is not retried: the fallback would refuse it too.
"""

import asyncio
import logging
from types import SimpleNamespace

import httpx
import pytest
from google.genai import errors

from app.domain.chat import BudgetSlots, ChatMessage, ChatUnavailable
from app.infrastructure.ai.chat import gemini_chat
from app.infrastructure.ai.chat.gemini_chat import (
    QUOTA_EXHAUSTED_MESSAGE,
    GeminiChatModel,
    generate_with_fallback,
)
from app.infrastructure.ai.cloud_vlm import _gemini

PRIMARY = "primary-model"
FALLBACK = "fallback-model"
#: Text that must never reach a log record.
USER_SECRET = "TIN-NHAN-RIENG-CUA-NGUOI-DUNG"
PROVIDER_DETAIL = "PROVIDER-DETAIL-MAY-ECHO-THE-PROMPT"
SLOW = object()


@pytest.fixture(autouse=True)
def isolated_gemini_config(tmp_path, monkeypatch):
    """No local .env or shell variable may choose the models of a test."""
    monkeypatch.setattr(_gemini, "PROJECT_ROOT", tmp_path)
    for name in ("GEMINI_API_KEY", "GEMINI_MODEL", "GEMINI_FALLBACK_MODEL"):
        monkeypatch.delenv(name, raising=False)


def _server(code: int, status: str) -> errors.ServerError:
    return errors.ServerError(
        code, {"error": {"code": code, "status": status, "message": PROVIDER_DETAIL}}
    )


def _client(code: int, status: str) -> errors.ClientError:
    return errors.ClientError(
        code, {"error": {"code": code, "status": status, "message": PROVIDER_DETAIL}}
    )


def _reply(text: str) -> SimpleNamespace:
    """A provider response that carries text and no tool call."""
    return SimpleNamespace(candidates=[], text=text)


class ScriptedClient:
    """A Gemini client whose models answer from a script, in order."""

    def __init__(self, script: dict[str, list]) -> None:
        self.script = {model: list(outcomes) for model, outcomes in script.items()}
        self.calls: list[dict] = []
        self.aio = self
        self.models = self

    async def generate_content(self, *, model, contents, config):
        self.calls.append({"model": model, "contents": contents, "config": config})
        outcome = self.script[model].pop(0)
        if outcome is SLOW:
            await asyncio.sleep(5)
        if isinstance(outcome, BaseException):
            raise outcome
        return outcome

    @property
    def models_called(self) -> list[str]:
        return [call["model"] for call in self.calls]


def _model(script: dict[str, list], *, fallback: str | None = FALLBACK):
    model = GeminiChatModel(
        model_name=PRIMARY, fallback_model_name=fallback, timeout_seconds=0.05
    )
    client = ScriptedClient(script)
    model._client = client  # type: ignore[assignment]
    return model, client


async def _complete(model: GeminiChatModel, user_input: str = "Xin chao"):
    return await model.complete(
        system_prompt="system",
        user_input=user_input,
        slots=BudgetSlots(),
        tools=(),
        history=(),
    )


class TestConfiguredFallback:
    """GEMINI_FALLBACK_MODEL names the fallback; unset means none."""

    def test_an_unset_variable_means_no_fallback(self):
        assert _gemini.configured_fallback_model_name() is None

    @pytest.mark.parametrize("value", ["", "   "])
    def test_an_empty_variable_means_no_fallback(self, monkeypatch, value):
        monkeypatch.setenv("GEMINI_FALLBACK_MODEL", value)
        assert _gemini.configured_fallback_model_name() is None

    def test_the_variable_names_the_fallback(self, monkeypatch):
        monkeypatch.setenv("GEMINI_FALLBACK_MODEL", " gemini-3.6-flash ")
        assert _gemini.configured_fallback_model_name() == "gemini-3.6-flash"

    def test_the_chat_reads_both_models_from_the_configuration(self, monkeypatch):
        monkeypatch.setenv("GEMINI_MODEL", "gemini-3.8-flash")
        monkeypatch.setenv("GEMINI_FALLBACK_MODEL", "gemini-3.6-flash")
        model = GeminiChatModel()
        assert model.model_name == "gemini-3.8-flash"
        assert model.fallback_model_name == "gemini-3.6-flash"

    def test_the_shared_primary_default_is_unchanged(self):
        # Ingestion and the Streamlit advisor read the same default.
        assert _gemini.configured_model_name() == "gemini-2.5-flash"


class TestPrimaryAnswers:
    @pytest.mark.asyncio
    async def test_a_healthy_primary_is_asked_once(self):
        model, client = _model({PRIMARY: [_reply("Chao ban")]})

        text, calls = await _complete(model)

        assert (text, calls) == ("Chao ban", ())
        assert client.models_called == [PRIMARY]
        assert model.answered_by == PRIMARY


class TestFallbackErrors:
    """503, 504, 404, 429 and every timeout switch to the fallback model."""

    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        "error",
        [
            _server(503, "UNAVAILABLE"),
            _server(504, "DEADLINE_EXCEEDED"),
            _client(404, "NOT_FOUND"),
            _client(429, "RESOURCE_EXHAUSTED"),
            httpx.ReadTimeout("read timed out"),
            httpx.ConnectTimeout("connect timed out"),
            httpx.PoolTimeout("pool timed out"),
            TimeoutError(),
        ],
        ids=lambda error: type(error).__name__ + str(getattr(error, "code", "")),
    )
    async def test_the_fallback_answers(self, error):
        model, client = _model({PRIMARY: [error], FALLBACK: [_reply("Du phong")]})

        text, _ = await _complete(model)

        assert text == "Du phong"
        assert client.models_called == [PRIMARY, FALLBACK]
        assert model.answered_by == FALLBACK

    @pytest.mark.asyncio
    async def test_a_primary_slower_than_the_timeout_falls_back(self):
        model, client = _model({PRIMARY: [SLOW], FALLBACK: [_reply("Nhanh")]})

        text, _ = await _complete(model)

        assert text == "Nhanh"
        assert client.models_called == [PRIMARY, FALLBACK]

    @pytest.mark.asyncio
    async def test_an_httpx2_timeout_falls_back(self):
        httpx2 = pytest.importorskip("httpx2")
        model, client = _model(
            {PRIMARY: [httpx2.ReadTimeout("read timed out")], FALLBACK: [_reply("Ok")]}
        )

        await _complete(model)

        assert client.models_called == [PRIMARY, FALLBACK]


class TestNoFallback:
    """A refusal on the request's merits is not retried on another model."""

    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        "error",
        [
            _client(400, "INVALID_ARGUMENT"),
            _client(401, "UNAUTHENTICATED"),
            _client(403, "PERMISSION_DENIED"),
            _server(500, "INTERNAL"),
            _server(502, "BAD_GATEWAY"),
            # A quota status on another code is not a quota of this model.
            _client(400, "RESOURCE_EXHAUSTED"),
            _client(401, "RESOURCE_EXHAUSTED"),
            _client(403, "RESOURCE_EXHAUSTED"),
            httpx.ConnectError("connection refused"),
            RuntimeError("boom"),
        ],
        ids=lambda error: "-".join(
            str(part)
            for part in (
                type(error).__name__,
                getattr(error, "code", ""),
                getattr(error, "status", ""),
            )
        ),
    )
    async def test_the_error_is_reported_without_a_second_call(self, error):
        model, client = _model({PRIMARY: [error], FALLBACK: [_reply("never")]})

        with pytest.raises(ChatUnavailable) as failure:
            await _complete(model)

        assert client.models_called == [PRIMARY]
        assert model.answered_by is None
        # The reported message is unchanged: the quota helper still reads
        # the status, as it did before the fallback existed.
        quota = getattr(error, "status", None) == "RESOURCE_EXHAUSTED"
        expected = (429, "quota") if quota else (503, "unavailable")
        assert (failure.value.status, failure.value.code) == expected

    @pytest.mark.asyncio
    async def test_without_a_fallback_the_primary_is_asked_once(self):
        model, client = _model({PRIMARY: [_server(503, "UNAVAILABLE")]}, fallback=None)

        with pytest.raises(ChatUnavailable) as failure:
            await _complete(model)

        assert client.models_called == [PRIMARY]
        assert (failure.value.status, failure.value.code) == (503, "unavailable")

    @pytest.mark.asyncio
    async def test_a_fallback_equal_to_the_primary_is_not_asked_twice(self):
        model, client = _model(
            {PRIMARY: [_server(503, "UNAVAILABLE")]}, fallback=PRIMARY
        )

        with pytest.raises(ChatUnavailable):
            await _complete(model)

        assert client.models_called == [PRIMARY]

    @pytest.mark.asyncio
    async def test_without_a_fallback_a_spent_quota_stays_a_429(self):
        model, _ = _model(
            {PRIMARY: [_client(429, "RESOURCE_EXHAUSTED")]}, fallback=None
        )

        with pytest.raises(ChatUnavailable) as failure:
            await _complete(model)

        assert (failure.value.status, failure.value.code) == (429, "quota")
        assert failure.value.message == QUOTA_EXHAUSTED_MESSAGE


class TestBothModelsFail:
    """The fallback is asked once; when it fails too, ADR 0010 applies."""

    @pytest.mark.asyncio
    async def test_a_failed_fallback_is_not_retried(self):
        model, client = _model(
            {
                PRIMARY: [_server(503, "UNAVAILABLE"), _reply("never")],
                FALLBACK: [_server(503, "UNAVAILABLE"), _reply("never")],
            }
        )

        with pytest.raises(ChatUnavailable) as failure:
            await _complete(model)

        assert client.models_called == [PRIMARY, FALLBACK]
        assert (failure.value.status, failure.value.code) == (503, "unavailable")
        assert failure.value.message == (
            "Trợ lý hội thoại tạm thời không phản hồi. Vui lòng thử lại."
        )
        assert model.answered_by is None

    @pytest.mark.asyncio
    async def test_a_fallback_that_times_out_reports_the_timeout(self):
        model, _ = _model(
            {PRIMARY: [_server(503, "UNAVAILABLE")], FALLBACK: [httpx.ReadTimeout("x")]}
        )

        with pytest.raises(ChatUnavailable) as failure:
            await _complete(model)

        assert (failure.value.status, failure.value.code) == (503, "timeout")
        assert failure.value.message == (
            "Trợ lý hội thoại phản hồi quá lâu. Vui lòng thử lại."
        )

    @pytest.mark.asyncio
    async def test_a_fallback_that_refuses_the_request_stays_a_503(self):
        model, _ = _model(
            {PRIMARY: [_server(503, "UNAVAILABLE")], FALLBACK: [_client(400, "X")]}
        )

        with pytest.raises(ChatUnavailable) as failure:
            await _complete(model)

        assert (failure.value.status, failure.value.code) == (503, "unavailable")

    @pytest.mark.asyncio
    async def test_two_spent_quotas_report_the_quota(self):
        model, client = _model(
            {
                PRIMARY: [_client(429, "RESOURCE_EXHAUSTED")],
                FALLBACK: [_client(429, "RESOURCE_EXHAUSTED")],
            }
        )

        with pytest.raises(ChatUnavailable) as failure:
            await _complete(model)

        assert client.models_called == [PRIMARY, FALLBACK]
        assert (failure.value.status, failure.value.code) == (429, "quota")
        assert failure.value.message == QUOTA_EXHAUSTED_MESSAGE

    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        ("primary", "fallback"),
        [
            (_server(503, "UNAVAILABLE"), _client(429, "RESOURCE_EXHAUSTED")),
            (_client(429, "RESOURCE_EXHAUSTED"), _server(503, "UNAVAILABLE")),
        ],
        ids=["busy-then-quota", "quota-then-busy"],
    )
    async def test_one_spent_quota_is_not_reported_as_a_quota(self, primary, fallback):
        model, _ = _model({PRIMARY: [primary], FALLBACK: [fallback]})

        with pytest.raises(ChatUnavailable) as failure:
            await _complete(model)

        assert (failure.value.status, failure.value.code) == (503, "unavailable")


class TestSamePrompt:
    """The fallback receives the very prompt the primary received."""

    @pytest.mark.asyncio
    async def test_the_fallback_gets_the_same_text_prompt_and_config(self):
        model, client = _model(
            {PRIMARY: [_server(503, "UNAVAILABLE")], FALLBACK: [_reply("Ok")]}
        )
        history = (
            ChatMessage(id=1, session_id=1, sender="user", content="Mua tai nghe"),
            ChatMessage(
                id=2,
                session_id=1,
                sender="assistant",
                content="Muc do an toan",
                tool_name="simulate_purchase_impact",
                tool_args={"price": "100000"},
                tool_result={"level": "SAFE"},
            ),
        )

        await model.complete(
            system_prompt="system",
            user_input="Con bao nhieu?",
            slots=BudgetSlots(),
            tools=({"name": "sum_amounts", "description": "Sum"},),
            history=history,
        )

        first, second = client.calls
        assert second["contents"] == first["contents"]
        assert second["config"] is first["config"]
        # A text prompt carries no function_call part, so Gemini 3 needs no
        # thought signature on either model.
        assert isinstance(second["contents"], str)
        assert "function_call" not in second["contents"]


class TestLogs:
    """The log names the models and never the prompt or the provider text."""

    @pytest.mark.asyncio
    async def test_a_fallback_is_logged_with_both_models(self, caplog):
        model, _ = _model(
            {PRIMARY: [_server(503, "UNAVAILABLE")], FALLBACK: [_reply("Ok")]}
        )

        with caplog.at_level(logging.INFO, logger=gemini_chat.logger.name):
            await _complete(model, user_input=USER_SECRET)

        logged = "\n".join(record.getMessage() for record in caplog.records)
        assert PRIMARY in logged and FALLBACK in logged
        assert "503" in logged
        assert USER_SECRET not in logged
        assert PROVIDER_DETAIL not in logged

    @pytest.mark.asyncio
    async def test_a_provider_status_text_is_not_logged(self, caplog):
        """The status comes from the response body, so a gateway controls it."""
        model, _ = _model(
            {
                PRIMARY: [_server(503, USER_SECRET)],
                FALLBACK: [_server(503, USER_SECRET)],
            }
        )

        with caplog.at_level(logging.INFO, logger=gemini_chat.logger.name):
            with pytest.raises(ChatUnavailable) as failure:
                await _complete(model)

        logged = "\n".join(record.getMessage() for record in caplog.records)
        assert "503" in logged
        assert USER_SECRET not in logged
        assert USER_SECRET not in str(failure.value.__cause__)

    @pytest.mark.asyncio
    async def test_a_double_failure_logs_no_prompt(self, caplog):
        model, _ = _model(
            {
                PRIMARY: [_server(503, "UNAVAILABLE")],
                FALLBACK: [_client(400, "INVALID_ARGUMENT")],
            }
        )

        with caplog.at_level(logging.INFO, logger=gemini_chat.logger.name):
            with pytest.raises(ChatUnavailable):
                await _complete(model, user_input=USER_SECRET)

        logged = "\n".join(record.getMessage() for record in caplog.records)
        assert USER_SECRET not in logged
        assert PROVIDER_DETAIL not in logged


class TestReusableFallback:
    """Another Gemini caller reuses the mechanism with its own config."""

    @pytest.mark.asyncio
    async def test_the_caller_learns_which_model_answered(self):
        client = ScriptedClient(
            {PRIMARY: [_client(404, "NOT_FOUND")], FALLBACK: [_reply("Gia 1.000.000d")]}
        )
        config = object()

        response, answered_by = await generate_with_fallback(
            client,
            models=(PRIMARY, FALLBACK),
            contents="Gia mot chiec xe dap?",
            config=config,
            timeout_seconds=0.05,
        )

        assert response.text == "Gia 1.000.000d"
        assert answered_by == FALLBACK
        assert [call["config"] for call in client.calls] == [config, config]
