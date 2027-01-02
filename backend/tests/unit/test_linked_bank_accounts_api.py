"""Unit tests for user-facing linked bank accounts CRUD endpoints."""

from types import SimpleNamespace

from fastapi.testclient import TestClient

from app.api.dependencies import UserContext, get_user_context
from app.main import app


class FakeQuery:
    def __init__(self, rows: list[dict], *, table_name: str):
        self.rows = rows
        self.table_name = table_name
        self._filters: list[tuple[str, object]] = []
        self._payload: dict | None = None
        self._op = "select"

    def select(self, *_args, **_kwargs):
        self._op = "select"
        return self

    def insert(self, payload: dict):
        self._op = "insert"
        self._payload = payload
        return self

    def update(self, payload: dict):
        self._op = "update"
        self._payload = payload
        return self

    def delete(self):
        self._op = "delete"
        return self

    def eq(self, key: str, value: object):
        self._filters.append((key, value))
        return self

    def order(self, *_args, **_kwargs):
        return self

    def limit(self, *_args, **_kwargs):
        return self

    def execute(self):
        matched = [
            row for row in self.rows if all(row.get(k) == v for k, v in self._filters)
        ]
        if self._op == "select":
            return SimpleNamespace(data=list(matched))
        if self._op == "insert":
            new_row = {
                "id": len(self.rows) + 1,
                "is_active": True,
                "verification_code": "KKB0A1B2C3D4",
                "verified_at": None,
                **self._payload,
            }
            self.rows.append(new_row)
            return SimpleNamespace(data=[new_row])
        if self._op == "update":
            for row in matched:
                row.update(self._payload)
            return SimpleNamespace(data=list(matched))
        if self._op == "delete":
            for row in matched:
                self.rows.remove(row)
            return SimpleNamespace(data=list(matched))
        raise AssertionError(f"Unsupported op {self._op}")


class FakeClient:
    def __init__(self):
        self.tables = {
            "accounts": [
                {"id": 101, "user_id": "user-1", "is_archived": False},
            ],
            "linked_bank_accounts": [],
        }

    def table(self, name: str) -> FakeQuery:
        return FakeQuery(self.tables[name], table_name=name)


def _client_with_fake_db() -> tuple[TestClient, FakeClient]:
    fake = FakeClient()

    def override_user():
        yield UserContext(client=fake, user_id="user-1")

    app.dependency_overrides[get_user_context] = override_user
    return TestClient(app), fake


def test_crud_linked_bank_accounts():
    client, _ = _client_with_fake_db()
    try:
        res = client.post(
            "/api/v1/linked-bank-accounts",
            json={
                "account_id": 101,
                "bank_code": "VietinBank",
                "account_number": "1028-7012-3456",
                "account_name": "TK chi tiêu",
            },
        )
        assert res.status_code == 201
        created = res.json()
        assert created["account_number"] == "102870123456"
        assert created["bank_code"] == "VietinBank"
        assert created["is_active"] is True
        assert created["verification_code"] == "KKB0A1B2C3D4"
        assert created["verified_at"] is None

        link_id = created["id"]
        list_res = client.get("/api/v1/linked-bank-accounts")
        assert list_res.status_code == 200
        assert len(list_res.json()) == 1

        patch_res = client.patch(
            f"/api/v1/linked-bank-accounts/{link_id}",
            json={"is_active": False},
        )
        assert patch_res.status_code == 200
        assert patch_res.json()["is_active"] is False

        del_res = client.delete(f"/api/v1/linked-bank-accounts/{link_id}")
        assert del_res.status_code == 204
        assert client.get("/api/v1/linked-bank-accounts").json() == []
    finally:
        app.dependency_overrides.clear()


def test_rejects_unowned_account_on_create():
    client, _ = _client_with_fake_db()
    try:
        res = client.post(
            "/api/v1/linked-bank-accounts",
            json={
                "account_id": 999,
                "bank_code": "VietinBank",
                "account_number": "102870123456",
            },
        )
        assert res.status_code == 422
    finally:
        app.dependency_overrides.clear()


def test_validation_and_update_delete_edge_cases():
    client, _ = _client_with_fake_db()
    try:
        assert (
            client.post(
                "/api/v1/linked-bank-accounts",
                json={
                    "account_id": 101,
                    "bank_code": "   ",
                    "account_number": "102870123456",
                },
            ).status_code
            == 422
        )
        assert (
            client.post(
                "/api/v1/linked-bank-accounts",
                json={
                    "account_id": 101,
                    "bank_code": "VietinBank",
                    "account_number": "12-3",
                },
            ).status_code
            == 422
        )

        created = client.post(
            "/api/v1/linked-bank-accounts",
            json={
                "account_id": 101,
                "bank_code": "VietinBank",
                "account_number": "102870123456",
            },
        ).json()
        link_id = created["id"]

        assert (
            client.patch(f"/api/v1/linked-bank-accounts/{link_id}", json={}).status_code
            == 422
        )
        assert (
            client.patch(
                f"/api/v1/linked-bank-accounts/{link_id}",
                json={"account_id": None},
            ).status_code
            == 422
        )
        # Nulls are refused, and verification covers a fixed bank and number.
        for body in (
            {"is_active": None},
            {"bank_code": None},
            {"bank_code": "ICB"},
            {"verified_at": "2027-01-02T00:00:00Z"},
        ):
            response = client.patch(
                f"/api/v1/linked-bank-accounts/{link_id}", json=body
            )
            assert response.status_code == 422, body
        patched = client.patch(
            f"/api/v1/linked-bank-accounts/{link_id}",
            json={"account_id": 101, "account_name": "  "},
        )
        assert patched.status_code == 200
        assert patched.json()["account_name"] is None

        assert (
            client.patch(
                "/api/v1/linked-bank-accounts/999", json={"is_active": False}
            ).status_code
            == 404
        )
        assert client.delete("/api/v1/linked-bank-accounts/999").status_code == 404
    finally:
        app.dependency_overrides.clear()


def test_another_users_link_cannot_be_seen_changed_or_deleted():
    client, fake = _client_with_fake_db()
    foreign = {
        "id": 7,
        "user_id": "user-2",
        "account_id": 900,
        "bank_code": "VietinBank",
        "account_number": "102870123456",
        "is_active": True,
        "verification_code": "KKBFFFFFFFFFF",
        "verified_at": None,
    }
    fake.tables["linked_bank_accounts"].append(dict(foreign))
    try:
        url = "/api/v1/linked-bank-accounts"
        assert client.get(url).json() == []
        assert client.patch(f"{url}/7", json={"is_active": False}).status_code == 404
        assert client.delete(f"{url}/7").status_code == 404
        assert fake.tables["linked_bank_accounts"] == [foreign]
    finally:
        app.dependency_overrides.clear()
