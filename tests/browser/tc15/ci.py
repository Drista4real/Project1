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
    """Only let the isolated Actions stack provision browser fixtures."""
    if (os.getenv("GITHUB_ACTIONS"), os.getenv("TV4_API"), os.getenv("TV4_AUTH")) != (
        "true", API, AUTH
    ):
        raise SystemExit("Requires the disposable TC15 Actions stack")
    config = HERE.parents[1] / "backend-e2e" / ".env.ci"
    anon = next(
        line.split("=", 1)[1] for line in config.read_text().splitlines()
        if line.startswith("TEST_ANON_KEY=")
    )
    prepare_accounts(anon)


def prepare_accounts(anon: str) -> None:
    """Provision separate accounts before starting the two Chrome sessions."""
    first, second = create_account(anon), create_account(anon)
    if first[0] == second[0] or first[2] == second[2]:
        raise ValueError("Each journey must use a different user and wallet")
    os.environ.update(
        TV4_EMAIL=first[0], TV4_PASSWORD=first[1],
        TV4_EMAIL_2=second[0], TV4_PASSWORD_2=second[1], TV4_ANON=anon,
    )


def create_account(anon: str) -> tuple[str, str, int]:
    """Register a test user and fund the empty default wallet via the API."""
    email = f"tc15-{secrets.token_hex(6)}@example.test"
    password = "Test1a" + secrets.token_hex(9)
    print(f"::add-mask::{email}", flush=True)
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
    return email, password, wallet["id"]


def verify_runs(directory: Path) -> list[dict]:
    """Fail on skipped cases, missing screenshots, or incorrect balance history."""
    cases = ET.parse(directory / "junit.xml").findall(".//testcase")
    if [case.get("name") for case in cases] != ["test_tc15[1]", "test_tc15[2]"]:
        raise ValueError("Expected two distinct TC15 attempts")
    if any(case.find(tag) is not None for case in cases for tag in ("skipped", "failure", "error")):
        raise ValueError("TC15 failed or skipped")
    runs = []
    for attempt in (1, 2):
        folder = directory / f"run-{attempt}"
        history = (folder / "state.log").read_text().splitlines()
        if history != ["0 100000", "1 40000", "1 40000", "0 100000", "0 100000"]:
            raise ValueError(f"Unexpected wallet history in run {attempt}")
        for shot in ("01-home", "02-saved", "03-reload", "04-restored"):
            if (folder / f"{shot}.png").stat().st_size <= 1000:
                raise ValueError(f"Incomplete screenshot {shot} in run {attempt}")
        runs.append({"attempt": attempt, "states": history, "screenshots": 4})
    return runs


def main() -> None:
    """Record the tested checkout as well as the source commit on PR runs."""
    prepare()
    result = subprocess.run([sys.executable, str(HERE / "run_tc15.py")])
    root = HERE.parent / "artifacts" / "tc15"
    if not root.is_dir():
        raise SystemExit("The browser suite did not start")
    directory = max(root.iterdir())
    print((directory / "tc15.log").read_text(encoding="utf8")[-4500:])
    result.check_returncode()
    summary = {
        "sha": os.environ["GITHUB_SHA"],
        "head_sha": os.environ["TC15_HEAD"],
        "browser": "chrome",
        "distinct_wallets": True,
        "runs": verify_runs(directory),
    }
    print(json.dumps(summary))
    (directory / "summary.json").write_text(json.dumps(summary, indent=2))


if __name__ == "__main__":
    main()
