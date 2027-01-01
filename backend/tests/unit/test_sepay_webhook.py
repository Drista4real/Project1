"""Unit tests for SePay webhook ingestion, classification, and internal transfers."""

from datetime import UTC, datetime
from decimal import Decimal
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient
from postgrest.exceptions import APIError

from app.api.v1.endpoints import sepay as sepay_endpoint
from app.application.sepay import (
    SepayWebhookService,
    extract_clean_description,
    find_matching_counterparty_account,
    match_category,
    parse_sepay_datetime,
)
from app.domain.interfaces.classifier_interface import ClassificationResult
from app.domain.sepay import (
    CategoryCandidate,
    LinkedBankAccount,
    SepayWebhookPayload,
)
from app.infrastructure.repositories.sepay import SupabaseSepayRepository
from app.main import app


class FakeClassifier:
    def __init__(self, label: str, confidence: float):
        self.result = ClassificationResult(label=label, confidence=confidence)
        self.calls: list[str] = []

    def classify(self, text: str) -> ClassificationResult:
        self.calls.append(text)
        return self.result


class FakeSepayRepository:
    def __init__(self, linked_accounts: list[LinkedBankAccount]):
        self.linked_accounts = linked_accounts
        self.created: list[dict] = []
        self.external_refs: set[str] = set()
        self.simulate_race_duplicate = False
        self.categories = [
            CategoryCandidate(
                id=10, name="Ăn uống & Đi chợ", is_income=False, pillar="needs"
            ),
            CategoryCandidate(
                id=11, name="Xăng xe & Giao thông", is_income=False, pillar="needs"
            ),
            CategoryCandidate(
                id=12,
                name="Mua sắm quần áo & Phụ kiện",
                is_income=False,
                pillar="wants",
            ),
            CategoryCandidate(
                id=13,
                name="Hóa đơn điện nước & Internet",
                is_income=False,
                pillar="needs",
            ),
            CategoryCandidate(
                id=14,
                name="Khám chữa bệnh & Thuốc men",
                is_income=False,
                pillar="needs",
            ),
            CategoryCandidate(
                id=15,
                name="Chi phí phát sinh khác",
                is_income=False,
                pillar="unexpected",
            ),
            CategoryCandidate(
                id=20, name="Lương & Thưởng", is_income=True, pillar="income"
            ),
        ]

    def find_linked_account(
        self, account_number: str, *, provider: str = "sepay"
    ) -> LinkedBankAccount | None:
        return next(
            (a for a in self.linked_accounts if a.account_number == account_number),
            None,
        )

    def list_user_linked_accounts(
        self, user_id: str, *, provider: str = "sepay"
    ) -> list[LinkedBankAccount]:
        return [a for a in self.linked_accounts if a.user_id == user_id]

    def transaction_exists(self, external_ref: str) -> bool:
        return external_ref in self.external_refs

    def list_categories(self, user_id: str) -> list[CategoryCandidate]:
        return self.categories

    def create_transaction(self, data: dict) -> int | None:
        if self.simulate_race_duplicate:
            return None
        ref = data.get("external_ref")
        if ref and ref in self.external_refs:
            return None
        if ref:
            self.external_refs.add(ref)
        self.created.append(data)
        return len(self.created)


VIETINBANK = LinkedBankAccount(
    id=1,
    user_id="user-1",
    account_id=101,
    bank_code="VietinBank",
    account_number="102870123456",
)
VCB = LinkedBankAccount(
    id=2,
    user_id="user-1",
    account_id=102,
    bank_code="Vietcombank",
    account_number="9988776655",
)
SHORT_ACC = LinkedBankAccount(
    id=3,
    user_id="user-1",
    account_id=103,
    bank_code="Test",
    account_number="1234",
)


def _payload(**overrides) -> SepayWebhookPayload:
    base = {
        "id": 92704,
        "gateway": "VietinBank",
        "transactionDate": "2026-12-31 14:30:00",
        "accountNumber": "102870123456",
        "content": "mua cà phê Highland",
        "transferType": "out",
        "transferAmount": Decimal("55000.00"),
    }
    base.update(overrides)
    return SepayWebhookPayload.model_validate(base)


def test_out_high_confidence_expense_is_verified():
    repo = FakeSepayRepository([VIETINBANK])
    classifier = FakeClassifier("Ăn uống", 0.94)
    service = SepayWebhookService(repo, lambda: classifier)

    result = service.process(_payload())

    assert result.status == "created"
    assert result.transaction_type == "expense"
    assert result.needs_review is False
    assert result.confidence_score == 0.94
    assert result.category_predicted == "Ăn uống"
    row = repo.created[0]
    assert row["transaction_type"] == "expense"
    assert row["account_id"] == 101
    assert row["category_id"] == 10
    assert row["is_verified"] is True
    assert row["pillar"] == "needs"
    assert row["external_ref"] == "sepay:92704"


def test_out_low_confidence_expense_is_marked_needs_review():
    repo = FakeSepayRepository([VIETINBANK])
    classifier = FakeClassifier("Khác", 0.42)
    service = SepayWebhookService(repo, lambda: classifier)

    result = service.process(_payload(id=92705, content="NGUYEN VAN A chuyen tien"))

    assert result.status == "created"
    assert result.transaction_type == "expense"
    assert result.needs_review is True
    assert result.confidence_score == 0.42
    row = repo.created[0]
    assert row["is_verified"] is False
    assert row["category_predicted"] == "Khác"
    assert row["category_id"] == 15


def test_out_without_classifier_still_records_expense_for_review():
    repo = FakeSepayRepository([VIETINBANK])
    service = SepayWebhookService(repo, lambda: None)

    result = service.process(_payload(id=92706, content="chuyen tien"))

    assert result.status == "created"
    assert result.transaction_type == "expense"
    assert result.needs_review is True
    assert repo.created[0]["is_verified"] is False
    assert repo.created[0]["category_id"] is None


def test_out_race_duplicate_returns_duplicate():
    repo = FakeSepayRepository([VIETINBANK])
    repo.simulate_race_duplicate = True
    service = SepayWebhookService(repo, lambda: FakeClassifier("Ăn uống", 0.9))

    assert service.process(_payload(id=92750)).status == "duplicate"


def test_internal_transfer_out_creates_transfer_and_in_is_skipped():
    repo = FakeSepayRepository([VIETINBANK, VCB])
    classifier = FakeClassifier("Khác", 0.30)
    service = SepayWebhookService(repo, lambda: classifier)

    out_result = service.process(
        _payload(
            id=92707,
            accountNumber="102870123456",
            content="Chuyen tien sang VCB 9988776655",
            transferType="out",
            transferAmount=Decimal("2000000.00"),
        )
    )
    in_result = service.process(
        _payload(
            id=92708,
            gateway="Vietcombank",
            accountNumber="9988776655",
            content="Nhan tu VietinBank 102870123456",
            transferType="in",
            transferAmount=Decimal("2000000.00"),
        )
    )

    assert out_result.status == "created"
    assert out_result.transaction_type == "transfer"
    assert out_result.needs_review is False
    assert in_result.status == "skipped_internal_in"
    assert len(repo.created) == 1
    assert repo.created[0]["account_id"] == 101
    assert repo.created[0]["to_account_id"] == 102
    assert repo.created[0]["category_id"] is None
    assert classifier.calls == []


def test_internal_transfer_race_duplicate_returns_duplicate():
    repo = FakeSepayRepository([VIETINBANK, VCB])
    repo.simulate_race_duplicate = True
    service = SepayWebhookService(repo, lambda: None)

    result = service.process(
        _payload(id=92751, content="Chuyen sang 9988776655", transferType="out")
    )
    assert result.status == "duplicate"


def test_external_incoming_creates_income_for_review():
    repo = FakeSepayRepository([VIETINBANK])
    service = SepayWebhookService(repo, lambda: None)

    result = service.process(
        _payload(
            id=92760,
            content="Luong thang 12",
            transferType="in",
            transferAmount=Decimal("15000000.00"),
        )
    )
    assert result.status == "created"
    assert result.transaction_type == "income"
    assert result.needs_review is True
    assert repo.created[0]["pillar"] == "income"

    repo.simulate_race_duplicate = True
    dup = service.process(_payload(id=92761, content="Luong", transferType="in"))
    assert dup.status == "duplicate"


def test_duplicate_webhook_is_ignored():
    repo = FakeSepayRepository([VIETINBANK])
    service = SepayWebhookService(repo, lambda: FakeClassifier("Ăn uống", 0.91))

    first = service.process(_payload(id=92709))
    second = service.process(_payload(id=92709))

    assert first.status == "created"
    assert second.status == "duplicate"
    assert len(repo.created) == 1


def test_unknown_account_is_ignored():
    repo = FakeSepayRepository([VIETINBANK])
    service = SepayWebhookService(repo, lambda: FakeClassifier("Ăn uống", 0.95))

    result = service.process(_payload(id=92710, accountNumber="000000000000"))

    assert result.status == "ignored"
    assert repo.created == []


def test_sepay_helpers_cover_edge_cases():
    assert parse_sepay_datetime("2026-12-31T07:30:00Z") == datetime(
        2026, 12, 31, 7, 30, tzinfo=UTC
    )
    assert parse_sepay_datetime("2026-12-31 14:30:00") == datetime(
        2026, 12, 31, 7, 30, tzinfo=UTC
    )
    assert extract_clean_description(_payload(content=None, description=None)) == ""
    assert (
        find_matching_counterparty_account(VIETINBANK, [VIETINBANK, SHORT_ACC], "!!!")
        is None
    )
    assert (
        find_matching_counterparty_account(VIETINBANK, [VIETINBANK, SHORT_ACC], "1234")
        is None
    )
    assert match_category(None, [], is_income=False) is None
    assert (
        match_category(
            "Ăn uống",
            [CategoryCandidate(id=1, name="Ăn uống", is_income=False)],
            is_income=False,
        ).id
        == 1
    )
    assert (
        match_category(
            "Không tồn tại",
            [CategoryCandidate(id=1, name="Ăn uống", is_income=False)],
            is_income=False,
        )
        is None
    )
    assert (
        match_category(
            "Ăn uống",
            [CategoryCandidate(id=1, name="Đi lại", is_income=False)],
            is_income=False,
        )
        is None
    )


def test_webhook_endpoint_auth_and_config_errors(monkeypatch):
    client = TestClient(app)
    body = {
        "id": 92711,
        "gateway": "VietinBank",
        "transactionDate": "2026-12-31 14:30:00",
        "accountNumber": "102870123456",
        "content": "mua ca phe",
        "transferType": "out",
        "transferAmount": 50000,
    }

    monkeypatch.setattr(
        sepay_endpoint,
        "get_settings",
        lambda: SimpleNamespace(
            sepay_webhook_api_key=None,
            supabase_url=None,
            supabase_service_role_key=None,
        ),
    )
    assert client.post("/api/v1/webhooks/sepay", json=body).status_code == 503

    monkeypatch.setattr(
        sepay_endpoint,
        "get_settings",
        lambda: SimpleNamespace(
            sepay_webhook_api_key=SimpleNamespace(
                get_secret_value=lambda: "secret-key"
            ),
            supabase_url=None,
            supabase_service_role_key=None,
        ),
    )
    assert client.post("/api/v1/webhooks/sepay", json=body).status_code == 401
    assert (
        client.post(
            "/api/v1/webhooks/sepay",
            json=body,
            headers={"Authorization": "Apikey wrong-key"},
        ).status_code
        == 401
    )
    assert (
        client.post(
            "/api/v1/webhooks/sepay",
            json=body,
            headers={"Authorization": "Apikey secret-key"},
        ).status_code
        == 503
    )


def test_webhook_endpoint_processes_valid_request(monkeypatch):
    monkeypatch.setattr(
        sepay_endpoint,
        "get_settings",
        lambda: SimpleNamespace(
            sepay_webhook_api_key=SimpleNamespace(
                get_secret_value=lambda: "secret-key"
            ),
            supabase_url="https://example.supabase.co",
            supabase_service_role_key=SimpleNamespace(get_secret_value=lambda: "svc"),
        ),
    )
    monkeypatch.setattr(sepay_endpoint, "create_client", lambda *_a, **_k: object())
    monkeypatch.setattr(
        sepay_endpoint,
        "SupabaseSepayRepository",
        lambda _client: FakeSepayRepository([VIETINBANK]),
    )
    monkeypatch.setattr(
        sepay_endpoint,
        "local_classifier",
        lambda: FakeClassifier("Ăn uống", 0.92),
    )

    client = TestClient(app)
    res = client.post(
        "/api/v1/webhooks/sepay",
        json={
            "id": 92712,
            "gateway": "VietinBank",
            "transactionDate": "2026-12-31 14:30:00",
            "accountNumber": "102870123456",
            "content": "mua ca phe",
            "transferType": "out",
            "transferAmount": 50000,
        },
        headers={"Authorization": "Apikey secret-key"},
    )
    assert res.status_code == 200
    assert res.json()["status"] == "created"
    assert res.json()["transaction_id"] == 1


class _StubTable:
    def __init__(self, data, error=None):
        self._data = data
        self._error = error

    def select(self, *_a, **_k):
        return self

    def insert(self, *_a, **_k):
        return self

    def eq(self, *_a, **_k):
        return self

    def or_(self, *_a, **_k):
        return self

    def limit(self, *_a, **_k):
        return self

    def execute(self):
        if self._error is not None:
            raise self._error
        return SimpleNamespace(data=self._data)


class _StubClient:
    def __init__(self, data, error=None):
        self._table = _StubTable(data, error=error)

    def table(self, _name):
        return self._table


def test_supabase_sepay_repository_paths():
    row = {
        "id": 1,
        "user_id": "u1",
        "account_id": 10,
        "bank_code": "VietinBank",
        "account_number": "102870123456",
    }
    repo = SupabaseSepayRepository(_StubClient([row]))
    assert repo.find_linked_account("102870123456").account_id == 10
    assert len(repo.list_user_linked_accounts("u1")) == 1
    assert repo.transaction_exists("sepay:1") is True

    empty_repo = SupabaseSepayRepository(_StubClient([]))
    assert empty_repo.find_linked_account("none") is None
    assert empty_repo.transaction_exists("sepay:2") is False
    assert empty_repo.create_transaction({}) is None

    cat_repo = SupabaseSepayRepository(
        _StubClient(
            [{"id": 5, "name": "Ăn uống", "is_income": False, "pillar": "needs"}]
        )
    )
    assert cat_repo.list_categories("u1")[0].id == 5

    insert_repo = SupabaseSepayRepository(_StubClient([{"id": 77}]))
    assert insert_repo.create_transaction({}) == 77

    dup_repo = SupabaseSepayRepository(
        _StubClient([], error=APIError({"code": "23505", "message": "duplicate"}))
    )
    assert dup_repo.create_transaction({}) is None

    err_repo = SupabaseSepayRepository(
        _StubClient([], error=APIError({"code": "50000", "message": "boom"}))
    )
    with pytest.raises(APIError):
        err_repo.create_transaction({})
