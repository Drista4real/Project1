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


def test_cloud_verify_only_checks_readiness_and_container(demo, monkeypatch):
    import sys
    from io import BytesIO

    monkeypatch.setattr(sys, "argv", ["demo.py", "verify", "--ai", "--cloud"])
    monkeypatch.setattr(demo.LocalApi, "login", lambda self: None)
    monkeypatch.setattr(demo, "verify", lambda api: None)
    monkeypatch.setattr(demo, "cloud_settings", lambda: pytest.fail("Read host keys"))
    calls = []

    def ready(url, **kwargs):
        calls.append(url)
        return BytesIO(b'{"status":"ready"}')

    def check(*args, stdin):
        assert args == ("exec", "-T", "api", "python", "-")
        assert stdin == (demo.HERE / "check_cloud.py").read_bytes()
        calls.append("container")

    monkeypatch.setattr(demo, "urlopen", ready)
    monkeypatch.setattr(demo, "compose", check)
    demo.main()
    assert calls == ["http://127.0.0.1:18000/ready/ai", "container"]


@pytest.fixture
def cloud_file(demo, monkeypatch, tmp_path):
    monkeypatch.setattr(demo, "ROOT", tmp_path)
    for name in (
        "FPT_API_KEY",
        "QWEN_BASE_URL",
        "QWEN_MODEL",
        "GEMINI_API_KEY",
        "GEMINI_MODEL",
        "GEMINI_INPUT_MODEL",
        "GEMINI_FALLBACK_MODEL",
    ):
        monkeypatch.delenv(name, raising=False)
    path = tmp_path / "backend/.env"
    path.parent.mkdir()
    path.write_text(
        'FPT_API_KEY="fake-fpt"\nGEMINI_API_KEY=fake-gemini\n'
        "SUPABASE_URL=https://remote.invalid\nTEST_DB_PASSWORD=remote\n"
        "GEMINI_MODEL=chat\nGEMINI_INPUT_MODEL=input\n"
        "GEMINI_FALLBACK_MODEL=\nQWEN_MODEL=receipt\n",
        encoding="utf-8",
    )
    return path


def test_cloud_settings_are_scoped_to_api(demo, cloud_file, monkeypatch):
    monkeypatch.setenv("GEMINI_MODEL", "override")
    cloud = demo.cloud_settings()
    assert cloud == {
        "FPT_API_KEY": "fake-fpt",
        "QWEN_BASE_URL": "https://mkp-api.fptcloud.com/v1",
        "QWEN_MODEL": "receipt",
        "GEMINI_API_KEY": "fake-gemini",
        "GEMINI_MODEL": "override",
        "GEMINI_INPUT_MODEL": "input",
        "GEMINI_FALLBACK_MODEL": "",
    }
    calls = []
    monkeypatch.setattr(
        demo.subprocess, "run", lambda args, **kw: calls.append((args, kw))
    )
    demo.configure()
    demo.compose("config", "--quiet", ai=True, cloud=cloud)
    demo.compose("config", "--quiet", ai=True)
    (args, opts), (local_args, _) = calls
    overlay = str(demo.HERE / "compose.cloud.yaml")
    assert overlay in args and overlay not in local_args
    assert opts["env"]["FPT_API_KEY"] == "fake-fpt"
    assert str(cloud_file) not in args
    for key in ("fake-fpt", "fake-gemini"):
        assert key not in str(args)
        for path in demo.RUNTIME.glob("*"):
            if path.is_file():
                assert key not in path.read_text(encoding="utf-8")


@pytest.mark.parametrize("name", ["GEMINI_API_KEY", "FPT_API_KEY"])
def test_cloud_requires_both_keys_without_echoing_values(
    demo, cloud_file, monkeypatch, name
):
    monkeypatch.setenv(name, " ")
    with pytest.raises(SystemExit, match=name) as error:
        demo.cloud_settings()
    assert "fake-" not in str(error.value)


def test_cloud_rejects_foreign_provider(demo, cloud_file, monkeypatch):
    monkeypatch.setenv("QWEN_BASE_URL", "https://mkp-api.fptcloud.com.invalid/v1")
    with pytest.raises(SystemExit, match="QWEN_BASE_URL"):
        demo.cloud_settings()
