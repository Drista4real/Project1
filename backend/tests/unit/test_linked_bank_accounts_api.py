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

    def range(self, *_args, **_kwargs):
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


def test_discrepancies_reconcile_and_switch_type():
    from datetime import UTC, datetime, timedelta

    client, fake = _client_with_fake_db()
    fake.tables["transactions"] = []
    rpc_calls: list[tuple[str, dict]] = []
    fake.rpc_result = []

    def fake_rpc(name, params):
        rpc_calls.append((name, params))
        return SimpleNamespace(execute=lambda: SimpleNamespace(data=fake.rpc_result))

    fake.rpc = fake_rpc
    link = {
        "id": 1,
        "user_id": "user-1",
        "account_id": 101,
        "bank_code": "VietinBank",
        "account_number": "102870123456",
        "is_active": True,
        "verification_code": "KKB1234567890",
        "verified_at": datetime.now(UTC).isoformat(),
        "discrepancy_amount": "-50000",
        "discrepancy_detected_at": (datetime.now(UTC) - timedelta(hours=2)).isoformat(),
    }
    fake.tables["linked_bank_accounts"].append(link)
    try:
        diffs = client.get("/api/v1/linked-bank-accounts/discrepancies")
        assert diffs.status_code == 200
        assert len(diffs.json()) == 1

        # Missing, null, empty, or whitespace-only request_id must be rejected
        # with 422 before calling the RPC.
        for bad_body in (
            {
                "entries": [
                    {
                        "amount": 50000,
                        "transaction_type": "expense",
                        "description": "Missing id",
                    }
                ]
            },
            {
                "request_id": None,
                "entries": [
                    {
                        "amount": 50000,
                        "transaction_type": "expense",
                        "description": "Null id",
                    }
                ],
            },
            {
                "request_id": "",
                "entries": [
                    {
                        "amount": 50000,
                        "transaction_type": "expense",
                        "description": "Empty id",
                    }
                ],
            },
            {
                "request_id": "   ",
                "entries": [
                    {
                        "amount": 50000,
                        "transaction_type": "expense",
                        "description": "Blank id",
                    }
                ],
            },
        ):
            bad_res = client.post(
                "/api/v1/linked-bank-accounts/1/reconcile", json=bad_body
            )
            assert bad_res.status_code == 422, bad_body
        assert rpc_calls == []

        # Empty RPC result maps to 404.
        assert (
            client.post(
                "/api/v1/linked-bank-accounts/999/reconcile",
                json={
                    "request_id": "req-404",
                    "entries": [
                        {
                            "amount": 50000,
                            "transaction_type": "expense",
                            "description": "Missing",
                        }
                    ],
                },
            ).status_code
            == 404
        )

        fake.rpc_result = {
            **link,
            "discrepancy_amount": "0",
            "discrepancy_detected_at": None,
        }
        reconciled = client.post(
            "/api/v1/linked-bank-accounts/1/reconcile",
            json={
                "request_id": "  req-abc-123  ",
                "entries": [
                    {
                        "amount": 50000,
                        "transaction_type": "expense",
                        "description": "Phí SMS bị thiếu",
                    }
                ],
            },
        )
        assert reconciled.status_code == 200
        assert float(reconciled.json()["discrepancy_amount"]) == 0
        rpc_name, rpc_params = rpc_calls[-1]
        assert rpc_name == "reconcile_bank_discrepancy"
        assert rpc_params["p_link_id"] == 1
        assert rpc_params["p_request_id"] == "req-abc-123"
        assert rpc_params["p_entries"][0]["amount"] == "50000"
        assert rpc_params["p_entries"][0]["description"] == "Phí SMS bị thiếu"

        now = datetime.now(UTC).isoformat()
        fake.rpc_result = [
            {
                "id": 55,
                "user_id": "00000000-0000-0000-0000-000000000001",
                "account_id": 101,
                "to_account_id": 200,
                "category_id": None,
                "amount": "500000.00",
                "transaction_type": "transfer",
                "transaction_date": now,
                "created_at": now,
                "updated_at": now,
                "is_verified": True,
                "external_ref": "sepay:55",
            }
        ]
        switched = client.post(
            "/api/v1/transactions/55/switch-type",
            json={"target_type": "transfer"},
        )
        assert switched.status_code == 200
        assert switched.json()["transaction_type"] == "transfer"
    finally:
        app.dependency_overrides.clear()


def test_profile_bank_only_mode_update():
    client, fake = _client_with_fake_db()
    fake.tables["accounts"][0].update(
        {"balance": "100000.00", "is_included_in_total": True}
    )
    fake.tables["profiles"] = [{"id": "user-1", "bank_only_mode": False}]
    try:
        res_on = client.patch(
            "/api/v1/manage/profile/me",
            json={"bank_only_mode": True},
        )
        assert res_on.status_code == 200
        assert res_on.json()["bank_only_mode"] is True

        res_off = client.patch(
            "/api/v1/manage/profile/me",
            json={"bank_only_mode": False},
        )
        assert res_off.status_code == 200
        assert res_off.json()["bank_only_mode"] is False
    finally:
        app.dependency_overrides.clear()
