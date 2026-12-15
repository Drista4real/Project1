"""The request's Supabase session maps Auth and data errors to safe HTTP codes.

``get_user_context`` is driven directly as a generator: the code before
``yield`` authenticates, and errors thrown at ``yield`` stand for failures
raised later by a repository during the request.
"""

from types import SimpleNamespace

import pytest
from fastapi import HTTPException
from fastapi.security import HTTPAuthorizationCredentials
from postgrest.exceptions import APIError
from pydantic import SecretStr
from supabase_auth.errors import AuthApiError

from app.api import dependencies
from app.domain.transactions import TransactionError

TOKEN = HTTPAuthorizationCredentials(scheme="Bearer", credentials="test-token")


class _Client:
    """A Supabase client double whose Auth answer is set per test."""

    def __init__(self, answer):
        self.answer = answer
        self.postgrest = SimpleNamespace(auth=lambda token: None)
        self.auth = SimpleNamespace(get_user=self._get_user)

    def _get_user(self, token):
        if isinstance(self.answer, Exception):
            raise self.answer
        return self.answer


@pytest.fixture
def supabase(monkeypatch):
    """Configure Supabase and return a setter for the Auth answer."""
    settings = SimpleNamespace(
        supabase_url="http://supabase.test",
        supabase_publishable_key=SecretStr("publishable-test-key"),
    )
    monkeypatch.setattr(dependencies, "get_settings", lambda: settings)

    def answer(value):
        monkeypatch.setattr(
            dependencies, "create_client", lambda *args, **kwargs: _Client(value)
        )
        return settings

    return answer


def _user(user_id="user-1"):
    return SimpleNamespace(user=SimpleNamespace(id=user_id))


def test_missing_supabase_configuration_is_unavailable(supabase):
    supabase(_user()).supabase_url = None
    with pytest.raises(HTTPException) as raised:
        next(dependencies.get_user_context(TOKEN))
    assert raised.value.status_code == 503


@pytest.mark.parametrize(("status", "expected"), [(500, 503), (429, 503), (401, 401)])
def test_auth_service_errors_keep_outages_apart_from_bad_tokens(
    supabase, status, expected
):
    supabase(AuthApiError("auth failed", status, None))
    with pytest.raises(HTTPException) as raised:
        next(dependencies.get_user_context(TOKEN))
    assert raised.value.status_code == expected


@pytest.mark.parametrize("answer", [None, SimpleNamespace(user=None)])
def test_a_token_without_a_user_is_unauthorized(supabase, answer):
    supabase(answer)
    with pytest.raises(HTTPException) as raised:
        next(dependencies.get_user_context(TOKEN))
    assert raised.value.status_code == 401


def test_a_valid_token_yields_the_owner(supabase):
    supabase(_user("owner-1"))
    context = next(dependencies.get_user_context(TOKEN))
    assert context.user_id == "owner-1"


@pytest.mark.parametrize(
    ("code", "expected"),
    [
        ("23505", 409),
        ("23P01", 409),
        ("P0001", 409),
        ("23503", 422),
        ("23514", 422),
        ("22P02", 422),
        ("42501", 403),
        ("PGRST301", 401),
        ("PGRST303", 401),
        ("XX000", 503),
    ],
)
def test_data_errors_map_to_http_codes(supabase, code, expected):
    supabase(_user())
    session = dependencies.get_user_context(TOKEN)
    next(session)
    with pytest.raises(HTTPException) as raised:
        session.throw(APIError({"code": code, "message": "private detail"}))
    assert raised.value.status_code == expected
    assert "private detail" not in str(raised.value.detail)


def test_a_domain_error_keeps_its_status_and_message(supabase):
    supabase(_user())
    session = dependencies.get_user_context(TOKEN)
    next(session)
    with pytest.raises(HTTPException) as raised:
        session.throw(TransactionError(404, "Không tìm thấy."))
    assert (raised.value.status_code, raised.value.detail) == (404, "Không tìm thấy.")
