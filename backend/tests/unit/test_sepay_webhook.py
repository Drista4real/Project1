"""Unit tests for SePay webhook ingestion, classification, and internal transfers."""

from decimal import Decimal
from types import SimpleNamespace

from fastapi.testclient import TestClient

from app.api.v1.endpoints import sepay as sepay_endpoint
from app.application.sepay import SepayWebhookService
from app.domain.interfaces.classifier_interface import ClassificationResult
from app.domain.sepay import (
    CategoryCandidate,
    LinkedBankAccount,
    SepayWebhookPayload,
)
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


def test_webhook_endpoint_rejects_missing_or_invalid_api_key(monkeypatch):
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

    assert client.post("/api/v1/webhooks/sepay", json=body).status_code == 401
    assert (
        client.post(
            "/api/v1/webhooks/sepay",
            json=body,
            headers={"Authorization": "Apikey wrong-key"},
        ).status_code
        == 401
    )
