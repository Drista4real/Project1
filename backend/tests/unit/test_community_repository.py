"""Repository contract checks for community visibility and ownership."""

from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from postgrest.exceptions import APIError

from app.domain.transactions import TransactionError
from app.infrastructure.repositories.community import SupabaseCommunityRepository


def result(data, count=None):
    return SimpleNamespace(data=data, count=count)


def repository_with_results(*responses):
    client = MagicMock()
    query = client.table.return_value
    for method in (
        "select", "order", "range", "in_", "eq", "limit", "delete", "insert"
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
