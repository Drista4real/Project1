"""Local demo configuration never sends Flutter to a remote service."""

import importlib.util
import json
from pathlib import Path

import pytest


@pytest.fixture
def demo(tmp_path, monkeypatch):
    source = Path(__file__).resolve().parents[2] / "dev/local/demo.py"
    spec = importlib.util.spec_from_file_location("local_demo", source)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    monkeypatch.setattr(module, "RUNTIME", tmp_path)
    monkeypatch.setattr(module, "ENV", tmp_path / "stack.env")
    return module


@pytest.mark.parametrize(
    ("android", "api_url", "auth_url"),
    [
        (False, "http://localhost:18000", "http://localhost:18001"),
        (True, "http://10.0.2.2:18000", "http://10.0.2.2:18001"),
    ],
)
def test_flutter_targets(demo, android, api_url, auth_url):
    assert demo.flutter_config("test-anon-key", android=android) == {
        "API_BASE_URL": api_url,
        "SUPABASE_URL": auth_url,
        "SUPABASE_ANON_KEY": "test-anon-key",
    }


def test_configure_preserves_identity_and_writes_both_targets(demo):
    initial = demo.configure()
    credentials = (demo.RUNTIME / "login.json").read_bytes()
    repeated = demo.configure()

    assert repeated["TEST_DB_PASSWORD"] == initial["TEST_DB_PASSWORD"]
    assert repeated["TEST_JWT_SECRET"] == initial["TEST_JWT_SECRET"]
    assert (demo.RUNTIME / "login.json").read_bytes() == credentials
    web = json.loads((demo.RUNTIME / "flutter-web.json").read_text())
    android = json.loads((demo.RUNTIME / "flutter-android.json").read_text())
    assert web["API_BASE_URL"] == "http://localhost:18000"
    assert web["SUPABASE_URL"] == "http://localhost:18001"
    assert android["API_BASE_URL"] == "http://10.0.2.2:18000"
    assert android["SUPABASE_URL"] == "http://10.0.2.2:18001"
    assert web["SUPABASE_ANON_KEY"] == repeated["TEST_ANON_KEY"]
    assert android["SUPABASE_ANON_KEY"] == repeated["TEST_ANON_KEY"]


@pytest.mark.parametrize("ai", [False, True])
def test_only_ai_build_adds_model_overlay(demo, monkeypatch, ai):
    calls = []
    monkeypatch.setattr(demo.subprocess, "run", lambda args, **kw: calls.append(args))
    demo.compose("config", "--quiet", ai=ai)
    assert (str(demo.HERE / "compose.ai.yaml") in calls[0]) is ai
    assert calls[0][-2:] == ["config", "--quiet"]


def test_ai_check_rejects_nonlocal_prediction(demo, monkeypatch):
    from io import BytesIO

    monkeypatch.setattr(
        demo, "urlopen", lambda *a, **kw: BytesIO(b'{"status":"ready"}')
    )
    api = demo.LocalApi("test")
    draft = {"source": "LOCAL", "amount": 40000, "category": "Ăn uống"}

    def predict(method, path, body):
        assert (method, path, body) == (
            "POST",
            "/ingestion/text",
            {"text": "ăn trưa 40k"},
        )
        return {"drafts": [draft]}

    monkeypatch.setattr(api, "request", predict)
    demo.verify_ai(api)
    draft["source"] = "CLOUD_FALLBACK"
    with pytest.raises(SystemExit, match="LOCAL"):
        demo.verify_ai(api)


def test_ai_check_explains_missing_model(demo, monkeypatch):
    def unavailable(*args, **kwargs):
        raise demo.HTTPError("http://localhost/ready/ai", 503, "", {}, None)

    monkeypatch.setattr(demo, "urlopen", unavailable)
    with pytest.raises(SystemExit, match="/ready/ai returned HTTP 503"):
        demo.verify_ai(demo.LocalApi("test"))
