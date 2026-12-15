"""Repository contract checks for community visibility and ownership."""

from datetime import date
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from postgrest.exceptions import APIError

from app.domain.transactions import TransactionError
from app.infrastructure.repositories import community as community_module
from app.infrastructure.repositories.community import SupabaseCommunityRepository


def result(data, count=None):
    return SimpleNamespace(data=data, count=count)


def repository_with_results(*responses):
    client = MagicMock()
    query = client.table.return_value
    for method in (
        "select",
        "order",
        "range",
        "in_",
        "eq",
        "limit",
        "delete",
        "insert",
        "update",
    ):
        getattr(query, method).return_value = query
    query.execute.side_effect = responses
    return SupabaseCommunityRepository(client, "alice"), client, query


def test_feed_counts_likes_and_comments_per_post_without_confusing_owners():
    posts = [
        {"id": 1, "user_id": "alice", "duration_days": 1, "start_date": "2026-12-01"},
        {"id": 2, "user_id": "bob", "duration_days": 1, "start_date": "2026-12-01"},
    ]
    repo, _, _ = repository_with_results(
        result(posts, 2),
        result([{"post_id": 1, "user_id": "bob"}, {"post_id": 2, "user_id": "alice"}]),
        result([{"post_id": 2}, {"post_id": 2}]),
    )

    feed = repo.list_posts(limit=10, offset=0)

    assert feed["total"] == 2
    own, other = feed["items"]
    assert (own.is_own_post, own.liked_by_me, own.likes_count, own.comments_count) == (
        True, False, 1, 0
    )
    assert (
        other.is_own_post, other.liked_by_me, other.likes_count, other.comments_count
    ) == (False, True, 1, 2)


def test_empty_feed_does_not_request_likes_or_comments():
    repo, client, _ = repository_with_results(result([], 0))

    feed = repo.list_posts(limit=10, offset=0)

    assert feed["items"] == []
    assert feed["total"] == 0
    client.table.assert_called_once_with("community_posts")


def test_delete_is_scoped_to_owner_and_missing_row_is_not_silently_accepted():
    repo, _, query = repository_with_results(result([]))

    with pytest.raises(TransactionError) as exc:
        repo.delete_post(42)

    assert exc.value.status == 404
    query.eq.assert_any_call("id", 42)
    query.eq.assert_any_call("user_id", "alice")


def test_liking_missing_post_does_not_write_a_like():
    repo, client, query = repository_with_results(result([]))

    with pytest.raises(TransactionError) as exc:
        repo.toggle_like(404)

    assert exc.value.status == 404
    client.table.assert_called_once_with("community_posts")
    query.insert.assert_not_called()


@pytest.mark.parametrize("already_liked", [True, False])
def test_toggle_like_returns_new_state_and_exact_count(already_liked):
    repo, _, query = repository_with_results(
        result([{"id": 7}]),
        result([{"post_id": 7}] if already_liked else []),
        result([]),
        result([], 3),
    )

    outcome = repo.toggle_like(7)

    assert outcome.liked_by_me is not already_liked
    assert outcome.likes_count == 3
    if already_liked:
        query.delete.assert_called_once()
        query.insert.assert_not_called()
    else:
        query.insert.assert_called_once_with({"post_id": 7, "user_id": "alice"})
        query.delete.assert_not_called()


def test_simultaneous_like_conflict_is_treated_as_already_liked():
    repo, _, _ = repository_with_results(
        result([{"id": 7}]),
        result([]),
        APIError({"message": "duplicate", "code": "23505"}),
        result([{"post_id": 7}], None),
    )

    outcome = repo.toggle_like(7)

    assert outcome.liked_by_me is True
    assert outcome.likes_count == 1


def _plan():
    return SimpleNamespace(
        id=7,
        title="Plan",
        total_income=Decimal("1000"),
        fixed_expenses=Decimal("100"),
        savings_target=Decimal("200"),
        spendable_budget=Decimal("700"),
        daily_allowance=Decimal("23.33"),
        duration_days=30,
        start_date=date(2026, 11, 1),
        groups=(),
    )


def _stub_plan_repository(monkeypatch):
    class PlanRepository:
        def __init__(self, client, user_id):
            self.client = client
            self.user_id = user_id

        def get(self, plan_id):
            assert plan_id == 7
            return _plan()

    monkeypatch.setattr(
        community_module, "SupabaseBudgetPlanRepository", PlanRepository
    )


def test_publishing_updates_the_existing_post_and_uses_updated_row(monkeypatch):
    _stub_plan_repository(monkeypatch)
    repo, _, query = repository_with_results(
        result([{"full_name": " Alice ", "avatar_url": " avatar "}]),
        result([{"id": 11}]),
        result([{"id": 11, "title": "updated"}]),
    )
    repo._load_single_post = lambda row: row

    post = repo.publish_plan(7, "caption")

    assert post["title"] == "updated"
    query.update.assert_called_once()
    payload = query.update.call_args.args[0]
    assert payload["user_id"] == "alice"
    assert payload["author_name"] == "Alice"
    assert payload["author_avatar_url"] == "avatar"
    assert payload["caption"] == "caption"
    assert payload["groups_snapshot"] == []


def test_duplicate_publish_reloads_the_concurrently_created_post(monkeypatch):
    _stub_plan_repository(monkeypatch)
    repo, _, _ = repository_with_results(
        result([]),
        result([]),
        APIError({"message": "duplicate", "code": "23505"}),
        result([{"id": 11, "title": "concurrent"}]),
    )
    repo._load_single_post = lambda row: row

    post = repo.publish_plan(7, None)

    assert post["title"] == "concurrent"


def test_publish_rejects_an_empty_insert_response(monkeypatch):
    _stub_plan_repository(monkeypatch)
    repo, _, _ = repository_with_results(
        result([]),
        result([]),
        result([]),
    )

    with pytest.raises(TransactionError) as caught:
        repo.publish_plan(7, None)

    assert caught.value.status == 409


def test_comment_insert_without_a_row_is_reported_as_conflict():
    repo, _, _ = repository_with_results(
        result([{"id": 7}]),
        result([]),
        result([]),
    )

    with pytest.raises(TransactionError) as caught:
        repo.add_comment(7, "hello")

    assert caught.value.status == 409


def test_non_duplicate_like_insert_errors_are_not_swallowed():
    error = APIError({"message": "invalid like", "code": "23514"})
    repo, _, _ = repository_with_results(
        result([{"id": 7}]),
        result([]),
        error,
    )

    with pytest.raises(APIError) as caught:
        repo.toggle_like(7)

    assert caught.value is error
