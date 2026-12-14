"""Prepare an isolated TC15 fixture and require evidence for both browser runs."""

import json
import os
import secrets
import subprocess
import sys
import xml.etree.ElementTree as ET
from pathlib import Path
from urllib.request import Request, urlopen

HERE = Path(__file__).resolve().parent
API = "http://127.0.0.1:18150"
AUTH = "http://127.0.0.1:18151"


def prepare() -> None:
    """Register one test user and fund the empty default wallet via the API."""
    if (os.getenv("GITHUB_ACTIONS"), os.getenv("TV4_API"), os.getenv("TV4_AUTH")) != (
        "true", API, AUTH
    ):
        raise SystemExit("Requires the disposable TC15 Actions stack")
    config = HERE.parents[1] / "backend-e2e" / ".env.ci"
    anon = next(
        line.split("=", 1)[1] for line in config.read_text().splitlines()
        if line.startswith("TEST_ANON_KEY=")
    )
    email = f"tc15-{secrets.token_hex(6)}@example.test"
    password = "Test1!" + secrets.token_hex(16)
    print(f"::add-mask::{password}", flush=True)
    payload = json.dumps({"email": email, "password": password}).encode()
    headers = {"apikey": anon, "Content-Type": "application/json"}
    with urlopen(Request(AUTH + "/auth/v1/signup", payload, headers), timeout=20):
        pass
    login = Request(AUTH + "/auth/v1/token?grant_type=password", payload, headers)
    with urlopen(login, timeout=20) as response:
        user = json.load(response)
    account_headers = {
        "Authorization": "Bearer " + user["access_token"],
        "Content-Type": "application/json",
    }
    accounts = Request(API + "/api/v1/accounts", headers=account_headers)
    with urlopen(accounts, timeout=20) as response:
        wallet, = json.load(response)
    assert float(wallet["balance"]) == 0
    setup = Request(
        API + "/api/v1/manage/accounts/" + str(wallet["id"]),
        json.dumps({"name": "TV4", "balance": "100000"}).encode(),
        account_headers,
        method="PATCH",
    )
    with urlopen(setup, timeout=20) as response:
        assert response.status == 200
    os.environ.update(TV4_EMAIL=email, TV4_PASSWORD=password, TV4_ANON=anon)


def main() -> None:
    """Fail on skipped cases, missing screenshots, or incorrect balance history."""
    prepare()
    result = subprocess.run([sys.executable, str(HERE / "run_tc15.py")])
    root = HERE.parent / "artifacts" / "tc15"
    if not root.is_dir():
        raise SystemExit("The browser suite did not start")
    directory = max(root.iterdir())
    print((directory / "tc15.log").read_text(encoding="utf8")[-4500:])
    result.check_returncode()
    cases = ET.parse(directory / "junit.xml").findall(".//testcase")
    assert len(cases) == 2 and all(
        x.find(tag) is None for x in cases for tag in ("skipped", "failure", "error")
    )
    summary = {"sha": os.environ["GITHUB_SHA"], "browser": "chrome", "runs": []}
    for attempt in (1, 2):
        folder = directory / f"run-{attempt}"
        history = (folder / "state.log").read_text().splitlines()
        assert history == ["0 100000", "1 40000", "1 40000", "0 100000", "0 100000"]
        for shot in ("01-home", "02-saved", "03-reload", "04-restored"):
            assert (folder / f"{shot}.png").stat().st_size > 1000
        summary["runs"].append({"attempt": attempt, "states": history, "screenshots": 4})
    print(json.dumps(summary))
    (directory / "summary.json").write_text(json.dumps(summary, indent=2))


if __name__ == "__main__":
    main()
