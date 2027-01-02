"""Require the expected results even when GitHub registers a check late."""

import json
import os
import re
import time
import urllib.request
from pathlib import Path

import yaml

WORKFLOWS = Path(__file__).resolve().parents[1] / "workflows"
ACTIONS = 15368
SONAR = ("SonarCloud Code Analysis", 12526)
# Each entry names the terminal check for a workflow. Selenium's final job
# already requires every member of the browser matrix and the web build.
TERMINAL = {
    "backend-java-e2e.yml": "backend-e2e",
    "classifier-data.yml": "dataset-tests",
    "frontend.yml": "flutter-checks",
    "selenium-web.yml": "Selenium browser gate",
    "tv4-d8.yml": "d8",
    "tv4-tc15.yml": "tc15",
    "performance.yml": "k6-baseline",
}


def matches(pattern: str, paths: set[str]) -> bool:
    """Project1 uses exact paths and recursive directory prefixes only."""
    prefix = pattern.removesuffix("**")
    if pattern.startswith("!") or any(c in prefix for c in "*?[]+"):
        raise ValueError(f"Unsupported PR path filter: {pattern}")
    if pattern.endswith("/**"):
        return any(path.startswith(prefix) for path in paths)
    return pattern in paths


def required_checks(paths: set[str]) -> set[tuple[str, int]]:
    required = {SONAR}
    for file in WORKFLOWS.glob("*.y*ml"):
        if file.name == "ci-gate.yml":
            continue
        # BaseLoader keeps 'on' as a string rather than the YAML 1.1 boolean.
        workflow = yaml.load(file.read_text(encoding="utf-8"), Loader=yaml.BaseLoader)
        if "pull_request" not in workflow["on"]:
            continue
        terminal = TERMINAL[file.name]
        names = {job.get("name", key) for key, job in workflow["jobs"].items()}
        if terminal not in names:
            raise ValueError(f"Missing terminal job {terminal} in {file.name}")
        trigger = workflow["on"]["pull_request"] or {}
        if set(trigger) - {"paths"}:
            raise ValueError(f"Unsupported pull_request filters in {file.name}")
        patterns = trigger.get("paths", [])
        if not patterns or any(matches(pattern, paths) for pattern in patterns):
            required.add((terminal, ACTIONS))
    return required


def verdict(runs: list[dict], required: set[tuple[str, int]]) -> tuple[str, list[str]]:
    """Only a successful result from the expected app satisfies a required job."""
    pending, failed, passed = [], [], []
    missing = required.copy()
    for run in runs:
        name = run["name"]
        key = (name, run["app"]["id"])
        if key == ("ci-gate", ACTIONS):
            continue
        missing.discard(key)
        if run["status"] != "completed":
            pending.append(name)
            continue
        result = run["conclusion"]
        if result == "success" or (key not in required and result in {"skipped", "neutral"}):
            passed.append(f"{name}: {result}")
        else:
            failed.append(f"{name}: {result}")
    if failed:
        return "fail", failed
    pending += [f"{name} (missing)" for name, _ in sorted(missing)]
    if pending:
        return "wait", pending
    return "pass", sorted(passed)


def pages(path: str, key: str | None = None):
    repo = os.environ["GITHUB_REPOSITORY"]
    token = os.environ["GH_TOKEN"]
    page = 1
    while True:
        sep = "&" if "?" in path else "?"
        request = urllib.request.Request(
            f"https://api.github.com/repos/{repo}/{path}{sep}per_page=100&page={page}",
            headers={"Authorization": f"Bearer {token}", "Accept": "application/vnd.github+json"},
        )
        with urllib.request.urlopen(request, timeout=30) as response:
            data = json.load(response)
        batch = data[key] if key else data
        yield from batch
        if len(batch) < 100:
            return
        page += 1


def changed_paths(number: int, count: int) -> set[str]:
    files = list(pages(f"pulls/{number}/files"))
    if not files or len(files) != count:
        raise ValueError("PR file list is empty, truncated or changed during this run")
    return {f[k] for f in files for k in ("filename", "previous_filename") if k in f}


def wait_for_checks(sha: str, required: set[tuple[str, int]], timeout: int = 2400) -> None:
    deadline = time.monotonic() + timeout
    previous = None
    while time.monotonic() < deadline:
        runs = list(pages(f"commits/{sha}/check-runs?filter=latest", "check_runs"))
        state, lines = verdict(runs, required)
        print(f"{state}: " + ", ".join(lines), flush=True)
        if state == "fail":
            raise SystemExit(1)
        # Give additional checks time to register even after required jobs pass.
        if state == "pass" and previous == lines:
            return
        previous = lines if state == "pass" else None
        time.sleep(15)
    raise SystemExit("Timed out waiting for successful checks")


def main() -> None:
    number = int(os.environ["PR_NUMBER"])
    count = int(os.environ["CHANGED_FILES"])
    sha = os.environ["HEAD_SHA"]
    if number < 1 or count < 1 or not re.fullmatch(r"[0-9a-f]{40}", sha):
        raise ValueError("Invalid PR metadata")
    required = required_checks(changed_paths(number, count))
    print("Required:", ", ".join(sorted(name for name, _ in required)), flush=True)
    wait_for_checks(sha, required)


if __name__ == "__main__":
    main()
