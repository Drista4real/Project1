"""Unit tests for SePay webhook ingestion, classification, and internal transfers."""

from dataclasses import replace
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient
from postgrest.exceptions import APIError

from app.api.v1.endpoints import sepay as sepay_endpoint
from app.application.sepay import (
    SepayWebhookService,
    extract_clean_description,
    match_category,
    mentions_account,
    parse_sepay_datetime,
)
from app.domain.interfaces.classifier_interface import ClassificationResult
from app.domain.sepay import (
    BankEntry,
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
        self.next_id = 0
        self.fail_next_merge = False
        self.simulate_race_duplicate = False
        self.balances: dict[int, Decimal] = {}
        self.discrepancies: dict[int, Decimal] = {}
        self.categories = [
            CategoryCandidate(id=10, name="Ăn uống & Đi chợ", is_income=False),
            CategoryCandidate(id=11, name="Xăng xe & Giao thông", is_income=False),
            CategoryCandidate(
                id=12, name="Mua sắm quần áo & Phụ kiện", is_income=False
            ),
            CategoryCandidate(
                id=13, name="Hóa đơn điện nước & Internet", is_income=False
            ),
            CategoryCandidate(
                id=14, name="Khám chữa bệnh & Thuốc men", is_income=False
            ),
            CategoryCandidate(id=15, name="Chi phí phát sinh khác", is_income=False),
            CategoryCandidate(id=20, name="Lương & Thưởng", is_income=True),
        ]

    def find_links(self, account_number: str) -> list[LinkedBankAccount]:
        return [a for a in self.linked_accounts if a.account_number == account_number]

    def verify_link(
        self,
        link_id: int,
        *,
        external_ref: str,
        sepay_id: int,
        transaction_date: datetime,
        accumulated: Decimal | None,
    ) -> str:
        link = next(
            (a for a in self.linked_accounts if a.id == link_id),
            None,
        )
        if link is None:
            return "ignored"
        if link.verified:
            return "duplicate" if link.verification_ref == external_ref else "ignored"
        updated = replace(link, verified=True, verification_ref=external_ref)
        self.linked_accounts = [
            updated if a is link else a for a in self.linked_accounts
        ]
        if accumulated is not None and accumulated > 0:
            self.balances[link.account_id] = accumulated
            self.discrepancies[link.id] = Decimal("0")
        return "verified"

    def list_user_links(self, user_id: str) -> list[LinkedBankAccount]:
        return [a for a in self.linked_accounts if a.user_id == user_id and a.verified]

    def find_delivery(self, user_id: str, external_ref: str) -> int | None:
        for row in self.created:
            if row["user_id"] == user_id and external_ref in (
                row["external_ref"],
                row.get("counterpart_ref"),
            ):
                return row["id"]
        return None

    def list_categories(self, user_id: str) -> list[CategoryCandidate]:
        return self.categories

    def create_transaction(self, data: dict) -> int | None:
        if self.simulate_race_duplicate:
            return None
        self.next_id += 1
        self.created.append({**data, "id": self.next_id})
        return self.next_id

    def find_bank_entries(self, user_id, *, kind, amount, since, until):
        return [
            BankEntry(
                id=row["id"],
                account_id=row["account_id"],
                transaction_date=datetime.fromisoformat(row["transaction_date"]),
                description=row["raw_description"] or "",
            )
            for row in self.created
            if row["user_id"] == user_id
            and row["transaction_type"] == kind
            and Decimal(row["amount"]) == amount
            and since <= datetime.fromisoformat(row["transaction_date"]) <= until
        ]

    def merge_transfer(self, user_id, *, out_id, in_id):
        if self.fail_next_merge:
            self.fail_next_merge = False
            raise ConnectionError("database unavailable")
        rows = {row["id"]: row for row in self.created}
        incoming = rows[in_id]
        # merge_sepay_transfer refuses rows that are already merged.
        if (rows[out_id]["transaction_type"], incoming["transaction_type"]) != (
            "expense",
            "income",
        ):
            return False
        self.created.remove(incoming)
        rows[out_id].update(
            transaction_type="transfer",
            to_account_id=incoming["account_id"],
            category_id=None,
            is_verified=True,
            counterpart_ref=incoming["external_ref"],
        )
        return True


VIETINBANK = LinkedBankAccount(
    id=1,
    user_id="user-1",
    account_id=101,
    bank_code="VietinBank",
    account_number="102870123456",
    verified=True,
)
VCB = LinkedBankAccount(
    id=2,
    user_id="user-1",
    account_id=102,
    bank_code="Vietcombank",
    account_number="9988776655",
    verified=True,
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
    assert "pillar" not in row  # reports follow the category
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


def _transfer_sides(out_text: str, in_text: str, **in_overrides):
    """Both webhooks of one transfer from VietinBank to Vietcombank."""
    amount = Decimal("2000000.00")
    return (
        _payload(id=92707, content=out_text, transferAmount=amount),
        _payload(
            **{
                "id": 92708,
                "gateway": "Vietcombank",
                "accountNumber": "9988776655",
                "content": in_text,
                "transferType": "in",
                "transferAmount": amount,
                "transactionDate": "2026-12-31 14:30:20",
                **in_overrides,
            }
        ),
    )


@pytest.mark.parametrize("incoming_first", [False, True])
@pytest.mark.parametrize(
    ("out_text", "in_text"),
    [
        ("Chuyen sang 9988776655", "Nhan tien"),
        ("Chuyen tien", "Nhan tu 102870123456"),
    ],
)
def test_both_sides_become_one_transfer(out_text, in_text, incoming_first):
    repo = FakeSepayRepository([VIETINBANK, VCB])
    service = SepayWebhookService(repo, lambda: FakeClassifier("Khác", 0.9))
    sides = _transfer_sides(out_text, in_text)

    first, second = (
        service.process(side) for side in (reversed(sides) if incoming_first else sides)
    )

    assert first.status == "created"
    assert second.transaction_type == "transfer"
    assert second.needs_review is False
    (row,) = repo.created
    assert (row["account_id"], row["to_account_id"]) == (101, 102)
    assert row["is_verified"] is True
    # A repeated delivery of either side is still recognised.
    assert [service.process(side).status for side in sides] == ["duplicate"] * 2
    assert len(repo.created) == 1


def test_income_that_mentions_another_linked_account_is_kept():
    repo = FakeSepayRepository([VIETINBANK, VCB])
    service = SepayWebhookService(repo, lambda: None)

    result = service.process(
        _payload(id=92770, transferType="in", content="Ban gui thay 9988776655")
    )

    assert result.transaction_type == "income"
    assert len(repo.created) == 1


@pytest.mark.parametrize(
    "in_overrides",
    [
        {"transferAmount": Decimal("1999999.00")},
        {"transactionDate": "2026-12-31 15:01:00"},
    ],
)
def test_different_amount_or_time_is_not_a_transfer(in_overrides):
    repo = FakeSepayRepository([VIETINBANK, VCB])
    service = SepayWebhookService(repo, lambda: None)

    for side in _transfer_sides("Chuyen sang 9988776655", "Nhan", **in_overrides):
        service.process(side)

    assert [row["transaction_type"] for row in repo.created] == ["expense", "income"]


def test_a_refund_of_the_same_amount_is_not_merged():
    repo = FakeSepayRepository([VIETINBANK, VCB])
    service = SepayWebhookService(repo, lambda: None)

    for side in _transfer_sides("Tra tien nha", "Hoan tien"):
        service.process(side)

    assert [row["transaction_type"] for row in repo.created] == ["expense", "income"]


def test_a_failed_merge_is_repeated_on_the_next_delivery():
    repo = FakeSepayRepository([VIETINBANK, VCB])
    service = SepayWebhookService(repo, lambda: None)
    out_side, in_side = _transfer_sides("Chuyen sang 9988776655", "Nhan tien")
    service.process(out_side)
    repo.fail_next_merge = True
    with pytest.raises(ConnectionError):
        service.process(in_side)
    assert len(repo.created) == 2

    assert service.process(in_side).transaction_type == "transfer"
    assert len(repo.created) == 1
    assert service.process(in_side).status == "duplicate"


def test_a_payment_without_a_category_needs_review():
    repo = FakeSepayRepository([VIETINBANK])
    repo.categories = []
    service = SepayWebhookService(repo, lambda: FakeClassifier("Ăn uống", 0.95))

    assert service.process(_payload()).needs_review is True
    assert repo.created[0]["is_verified"] is False


@pytest.mark.parametrize(
    ("links", "overrides", "reason"),
    [
        ([], {}, "no active link"),
        ([VIETINBANK], {"gateway": "ICB"}, "another bank name"),
        ([replace(VIETINBANK, verified=False)], {}, "no valid code"),
        ([replace(VIETINBANK, verified=False)], {"transferType": "in"}, "not verified"),
    ],
)
def test_an_ignored_delivery_logs_why(links, overrides, reason, caplog):
    service = SepayWebhookService(FakeSepayRepository(links), lambda: None)

    assert service.process(_payload(**overrides)).status == "ignored"

    assert reason in caplog.text
    assert "102870123456" not in caplog.text


@pytest.mark.parametrize(
    ("text", "found"),
    [
        ("hoa don 12 3456", False),
        ("don 91234567", False),
        ("sang TK123456.", True),
        ("123456", True),
    ],
)
def test_an_account_number_must_be_written_in_one_piece(text, found):
    assert mentions_account(text, "123456") is found
    assert mentions_account("1234", "1234") is False


PENDING = replace(VIETINBANK, verified=False, verification_code="KKB0A1B2C3D4")


def test_an_outgoing_transfer_with_the_code_verifies_the_link():
    repo = FakeSepayRepository([PENDING])
    service = SepayWebhookService(repo, lambda: None)

    assert service.process(_payload(id=1, content="mua ca phe")).status == "ignored"
    assert repo.created == []

    # Fresh wallet: verification sets initial balance without logging an expense.
    verify_payload = _payload(
        id=2,
        content="CT DEN kkb0a1 b2c3d4-GD 99",
        transferAmount=Decimal("10000.00"),
        accumulated=Decimal("5000000.00"),
    )
    first = service.process(verify_payload)
    second = service.process(verify_payload)
    assert first.status == "verified"
    assert second.status == "duplicate"
    assert repo.linked_accounts[0].verified
    assert repo.linked_accounts[0].verification_ref == "sepay:2"
    assert repo.balances[101] == Decimal("5000000.00")
    assert repo.discrepancies[1] == Decimal("0")
    assert repo.created == []
    assert (
        sum(
            Decimal(r["amount"])
            for r in repo.created
            if r["transaction_type"] == "expense"
        )
        == 0
    )

    assert service.process(_payload(id=3, content="mua ca phe")).status == "created"
    assert len(repo.created) == 1


def test_verification_with_unreadable_date_skips_initial_balance():
    repo = FakeSepayRepository([PENDING])
    service = SepayWebhookService(repo, lambda: None)

    result = service.process(
        _payload(
            id=4,
            content="KKB0A1B2C3D4",
            transactionDate="31/12/2026 2:30 PM",
            accumulated=Decimal("2000000.00"),
        )
    )
    assert result.status == "verified"
    assert repo.linked_accounts[0].verified
    assert 101 not in repo.balances
    assert repo.created == []


def test_sending_money_to_an_account_does_not_verify_it():
    repo = FakeSepayRepository([PENDING])
    service = SepayWebhookService(repo, lambda: None)

    result = service.process(_payload(transferType="in", content="KKB0A1B2C3D4"))

    assert result.status == "ignored"
    assert not repo.linked_accounts[0].verified


def test_an_unverified_claim_does_not_take_the_owners_transactions():
    claim = replace(PENDING, id=9, user_id="user-2", account_id=900)
    repo = FakeSepayRepository([claim, VIETINBANK])
    service = SepayWebhookService(repo, lambda: None)

    service.process(_payload())

    assert repo.created[0]["user_id"] == "user-1"


def test_the_same_number_at_another_bank_is_a_different_account():
    other_bank = replace(VCB, user_id="user-2", account_number="102870123456")
    repo = FakeSepayRepository([other_bank, VIETINBANK])
    service = SepayWebhookService(repo, lambda: None)

    service.process(_payload(gateway="Vietin Bank"))

    assert repo.created[0]["user_id"] == "user-1"


def test_another_users_row_with_the_same_key_does_not_block():
    repo = FakeSepayRepository([VIETINBANK])
    repo.created.append({"id": 0, "user_id": "user-2", "external_ref": "sepay:92704"})
    service = SepayWebhookService(repo, lambda: FakeClassifier("Ăn uống", 0.9))

    assert service.process(_payload()).status == "created"


class BrokenClassifier:
    def classify(self, text: str) -> ClassificationResult:
        raise RuntimeError("model failed")


def _unavailable_classifier():
    raise RuntimeError("cannot load")


@pytest.mark.parametrize("provider", [BrokenClassifier, _unavailable_classifier])
def test_a_model_failure_keeps_the_payment_for_review(provider):
    repo = FakeSepayRepository([VIETINBANK])

    result = SepayWebhookService(repo, provider).process(_payload())

    assert (result.status, result.needs_review) == ("created", True)
    assert repo.created[0]["category_id"] is None


def test_an_unreadable_date_keeps_the_payment_for_review():
    repo = FakeSepayRepository([VIETINBANK])
    service = SepayWebhookService(repo, lambda: FakeClassifier("Ăn uống", 0.95))

    result = service.process(_payload(transactionDate="31/12/2026 2:30 PM"))

    assert (result.status, result.needs_review) == ("created", True)
    saved = datetime.fromisoformat(repo.created[0]["transaction_date"])
    assert datetime.now(UTC) - saved < timedelta(minutes=1)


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
    assert "pillar" not in repo.created[0]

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
        self.filters: list[tuple] = []

    def _step(self, *args, **_kwargs):
        self.filters.append(args)
        return self

    select = insert = update = eq = or_ = like = gte = lte = limit = _step

    def execute(self):
        if self._error is not None:
            raise self._error
        return SimpleNamespace(data=self._data)


class _StubClient:
    def __init__(self, data, error=None):
        self.query = _StubTable(data, error=error)

    def table(self, _name):
        return self.query

    def rpc(self, name, params):
        self.called = (name, params)
        return self.query


DUPLICATE = APIError({"code": "23505", "message": "duplicate"})
BROKEN = APIError({"code": "50000", "message": "boom"})


def test_supabase_links():
    row = {
        "id": 1,
        "user_id": "u1",
        "account_id": 10,
        "bank_code": "VietinBank",
        "account_number": "102870123456",
        "verification_code": "KKB1",
        "verified_at": None,
    }
    client = _StubClient([row, {**row, "id": 2, "verified_at": "2027-01-02"}])
    repo = SupabaseSepayRepository(client)
    assert [link.verified for link in repo.find_links("102870123456")] == [False, True]
    assert ("is_active", True) in client.query.filters
    assert ("accounts.is_archived", False) in client.query.filters
    assert [link.id for link in repo.list_user_links("u1")] == [2]
    assert (
        repo.verify_link(
            1,
            external_ref="sepay:1",
            sepay_id=1,
            transaction_date=datetime(2027, 1, 2, tzinfo=UTC),
            accumulated=Decimal("1000.00"),
        )
        == "ignored"
    )
    for status in ("verified", "duplicate", "conflict", "ignored", "unexpected"):
        rpc_repo = SupabaseSepayRepository(_StubClient(status))
        expected = status if status != "unexpected" else "ignored"
        assert (
            rpc_repo.verify_link(
                1,
                external_ref="sepay:1",
                sepay_id=1,
                transaction_date=datetime(2027, 1, 2, tzinfo=UTC),
                accumulated=None,
            )
            == expected
        )
    with pytest.raises(APIError):
        SupabaseSepayRepository(_StubClient(None, error=BROKEN)).verify_link(
            1,
            external_ref="sepay:1",
            sepay_id=1,
            transaction_date=datetime(2027, 1, 2, tzinfo=UTC),
            accumulated=None,
        )


def test_supabase_transactions():
    client = _StubClient([{"id": 77}])
    repo = SupabaseSepayRepository(client)
    assert repo.find_delivery("u1", "sepay:1") == 77
    assert ("user_id", "u1") in client.query.filters
    assert repo.create_transaction({}) == 77

    empty = SupabaseSepayRepository(_StubClient([]))
    assert empty.find_delivery("u1", "sepay:2") is None
    assert empty.create_transaction({}) is None
    duplicate = SupabaseSepayRepository(_StubClient([], error=DUPLICATE))
    assert duplicate.create_transaction({}) is None
    with pytest.raises(APIError):
        SupabaseSepayRepository(_StubClient([], error=BROKEN)).create_transaction({})

    categories = _StubClient([{"id": 5, "name": "Ăn uống", "is_income": False}])
    assert SupabaseSepayRepository(categories).list_categories("u1")[0].id == 5


def test_supabase_transfer_sides():
    now = datetime(2026, 12, 31, 7, 30, tzinfo=UTC)
    row = {"id": 3, "transaction_date": now.isoformat(), "raw_description": None}
    client = _StubClient([{**row, "account_id": 9}, {**row, "account_id": None}])
    entries = SupabaseSepayRepository(client).find_bank_entries(
        "u1", kind="income", amount=Decimal("5.00"), since=now, until=now
    )
    assert entries == [BankEntry(id=3, account_id=9, transaction_date=now)]
    assert ("user_id", "u1") in client.query.filters
    assert ("amount", "5.00") in client.query.filters

    merge = _StubClient(True)
    assert SupabaseSepayRepository(merge).merge_transfer("u1", out_id=1, in_id=2)
    assert merge.called == (
        "merge_sepay_transfer",
        {"p_user_id": "u1", "p_out_id": 1, "p_in_id": 2, "p_verified": True},
    )


def test_atm_withdrawal_and_cash_deposit_detection():
    from app.application.sepay import detect_cash_movement

    assert detect_cash_movement("", "out") is None
    assert detect_cash_movement("RUT TIEN MAT TAI ATM VCB", "out") == "atm_withdrawal"
    assert detect_cash_movement("Rút tiền ATM 500k", "out") == "atm_withdrawal"
    assert detect_cash_movement("ATM WITHDRAWAL 500000", "out") == "atm_withdrawal"
    assert detect_cash_movement("NOP TIEN MAT TAI QUAY", "in") == "cash_deposit"
    assert detect_cash_movement("Gửi tiền mặt vào TK", "in") == "cash_deposit"
    # Similar wording that is NOT an ATM withdrawal or cash deposit
    assert detect_cash_movement("Thanh toan hoa don atm", "out") is None
    assert detect_cash_movement("Tra no tien mat cho Lan", "out") is None


def test_atm_withdrawal_and_cash_deposit_record_transfer():
    class CashRepo(FakeSepayRepository):
        def __init__(self, links, *, cash_id=200, bank_only=False):
            super().__init__(links)
            self.cash_id = cash_id
            self.bank_only = bank_only
            self.recorded: list[dict] = []
            self._refs: set[str] = set()

        def find_cash_account_id(self, user_id: str) -> int | None:
            return self.cash_id

        def is_bank_only_mode(self, user_id: str) -> bool:
            return self.bank_only

        def record_sepay_transaction(self, data: dict) -> tuple[int | None, str]:
            self.recorded.append(data)
            if data["external_ref"] in self._refs:
                return None, "duplicate"
            self._refs.add(data["external_ref"])
            return len(self.recorded), "created"

    repo = CashRepo([VIETINBANK])
    classifier = FakeClassifier("Khác", 0.3)
    service = SepayWebhookService(repo, lambda: classifier)

    atm = service.process(
        _payload(
            id=801,
            content="RUT TIEN MAT TAI ATM",
            transferType="out",
            transferAmount=Decimal("500000.00"),
            accumulated=Decimal("1500000.00"),
        )
    )
    assert atm.transaction_type == "transfer"
    assert atm.needs_review is False
    assert repo.recorded[0]["account_id"] == 101
    assert repo.recorded[0]["to_account_id"] == 200
    assert repo.recorded[0]["accumulated"] == "1500000.00"
    assert classifier.calls == []

    deposit = service.process(
        _payload(
            id=802,
            content="NOP TIEN MAT",
            transferType="in",
            transferAmount=Decimal("200000.00"),
        )
    )
    assert deposit.transaction_type == "transfer"
    assert repo.recorded[1]["account_id"] == 200
    assert repo.recorded[1]["to_account_id"] == 101

    # Duplicate via RPC returns duplicate
    assert (
        service.process(
            _payload(id=801, content="RUT TIEN MAT TAI ATM", transferType="out")
        ).status
        == "duplicate"
    )

    # Bank-only mode turns ATM withdrawal into an expense
    bank_only_repo = CashRepo([VIETINBANK], bank_only=True)
    bank_only_service = SepayWebhookService(
        bank_only_repo, lambda: FakeClassifier("Khác", 0.9)
    )
    res_bo = bank_only_service.process(
        _payload(id=803, content="RUT ATM 500K", transferType="out")
    )
    assert res_bo.transaction_type == "expense"

    # Read error on bank_only_mode propagates instead of misclassifying as transfer
    class BrokenModeRepo(CashRepo):
        def is_bank_only_mode(self, user_id: str) -> bool:
            raise APIError({"code": "50000", "message": "db down"})

    broken_repo = BrokenModeRepo([VIETINBANK])
    with pytest.raises(APIError):
        SepayWebhookService(broken_repo, lambda: None).process(
            _payload(id=804, content="RUT ATM 500K", transferType="out")
        )
    assert broken_repo.recorded == []


def test_supabase_cash_and_rpc_methods():
    class _CashClient(_StubClient):
        def table(self, name):
            q = super().table(name)
            q.order = lambda *_a, **_k: q
            return q

    cash_client = _CashClient([{"id": 99}])
    assert SupabaseSepayRepository(cash_client).find_cash_account_id("u1") == 99
    assert SupabaseSepayRepository(_CashClient([])).find_cash_account_id("u1") is None

    bo_client = _StubClient([{"bank_only_mode": True}])
    assert SupabaseSepayRepository(bo_client).is_bank_only_mode("u1") is True
    bo_off = _StubClient([{"bank_only_mode": False}])
    assert SupabaseSepayRepository(bo_off).is_bank_only_mode("u1") is False
    assert SupabaseSepayRepository(_StubClient([])).is_bank_only_mode("u1") is False
    missing_col = _StubClient([], error=APIError({"code": "42703", "message": "col"}))
    with pytest.raises(APIError):
        SupabaseSepayRepository(missing_col).is_bank_only_mode("u1")
    db_err = _StubClient([], error=APIError({"code": "50000", "message": "boom"}))
    with pytest.raises(APIError):
        SupabaseSepayRepository(db_err).is_bank_only_mode("u1")

    rpc_client = _StubClient([{"transaction_id": 77, "status": "created"}])
    assert SupabaseSepayRepository(rpc_client).record_sepay_transaction(
        {
            "link_id": 1,
            "bank_account_id": 10,
            "user_id": "u1",
            "account_id": 10,
            "to_account_id": None,
            "category_id": None,
            "amount": "100",
            "transaction_type": "expense",
            "raw_description": "x",
            "clean_description": "x",
            "category_predicted": None,
            "confidence_score": 0.0,
            "is_verified": False,
            "transaction_date": "2026-12-31T00:00:00+00:00",
            "external_ref": "sepay:1",
            "sepay_id": 1,
            "accumulated": None,
        }
    ) == (77, "created")

    empty_rpc = _StubClient([])
    assert SupabaseSepayRepository(empty_rpc).record_sepay_transaction(
        {
            "link_id": 1,
            "bank_account_id": 10,
            "user_id": "u1",
            "account_id": 10,
            "to_account_id": None,
            "category_id": None,
            "amount": "100",
            "transaction_type": "expense",
            "raw_description": "x",
            "clean_description": "x",
            "category_predicted": None,
            "confidence_score": 0.0,
            "is_verified": False,
            "transaction_date": "2026-12-31T00:00:00+00:00",
            "external_ref": "sepay:1",
            "sepay_id": 1,
            "accumulated": None,
        }
    ) == (None, "ignored")
