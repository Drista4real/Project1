"""Run from a disposable project checkout. Uses a local test user only."""

import json
import os
import shutil
import subprocess
import sys
import threading
from datetime import datetime, timezone
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlsplit

root = Path(__file__).resolve().parents[3]

front = root / "frontend"
browser = root / "tests/browser"
assert (front / "pubspec.yaml").is_file() and (
    browser / "scenarios/test_smoke.py"
).is_file()


def local(key: str) -> str:
    """Accept only a local service with a real test port."""
    value = os.environ[key].rstrip("/")
    u = urlsplit(value)
    if (
        u.scheme != "http"
        or u.hostname != "127.0.0.1"
        or not u.port
        or u.port == 1
        or u.username
    ):
        raise SystemExit("Local endpoint required")
    return value


def main() -> None:
    """Build a TC15-only bundle and launch Chrome twice via pytest."""
    api = local("TV4_API")
    auth = local("TV4_AUTH")
    if (
        not os.environ["TV4_EMAIL"].endswith("@example.test")
        or not os.environ["TV4_PASSWORD"]
    ):
        raise ValueError("Test user required")
    web = front / "build/tc15-web"
    subprocess.run(
        [
            shutil.which("flutter"),
            "build",
            "web",
            "--release",
            "--output=build/tc15-web",
            "--no-pub",
            "--no-web-resources-cdn",
            "--dart-define=ENABLE_WEB_SEMANTICS=true",
            "--dart-define=API_BASE_URL=" + api,
            "--dart-define=SUPABASE_URL=" + auth,
            "--dart-define=SUPABASE_ANON_KEY=" + os.environ["TV4_ANON"],
        ],
        cwd=front,
        check=True,
    )
    (web / "tv4-config.json").write_text(
        json.dumps({"api": api, "auth": auth, "scope": "tc15"})
    )
    out = (
        browser
        / "artifacts"
        / "tc15"
        / datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
    )
    out.mkdir(parents=True)
    env = dict(
        os.environ,
        BROWSER_TEST_NAME="chrome",
        BROWSER_TEST_BASE_URL="http://127.0.0.1:5173",
        BROWSER_TEST_ARTIFACTS=str(out),
        SE_AVOID_STATS="true",
    )
    with ThreadingHTTPServer(
        ("127.0.0.1", 5173), partial(SimpleHTTPRequestHandler, directory=str(web))
    ) as server:
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            with (out / "tc15.log").open("wb") as log:
                code = subprocess.call(
                    [
                        sys.executable,
                        "-m",
                        "pytest",
                        "tc15/test_tc15.py",
                        "-x",
                        "-v",
                        "--tb=short",
                        "--junitxml=" + str(out / "junit.xml"),
                    ],
                    cwd=browser,
                    env=env,
                    stdout=log,
                    stderr=subprocess.STDOUT,
                )
        finally:
            server.shutdown()
            thread.join(5)
    print(out)
    sys.exit(code)


if __name__ == "__main__":
    main()
