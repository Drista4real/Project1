"""Wait for every other check on a pull request commit and fail if any did.

Workflows here run only when their paths change, so a ruleset cannot require
each one by name: a skipped workflow would leave its check pending forever.
This gate always runs, waits for the checks that did start on the same commit
and turns them into one required result.
"""

import json
import os
import sys
import time
import urllib.request

PASSING = {"success", "skipped", "neutral"}


def verdict(runs: list[dict], own_name: str) -> tuple[str, list[str]]:
    """Return ("wait" | "pass" | "fail", lines) for the latest check runs."""
    others = [r for r in runs if r["name"] != own_name]
    pending = [r["name"] for r in others if r["status"] != "completed"]
    if pending:
        return "wait", pending
    failed = [f'{r["name"]}: {r["conclusion"]}' for r in others if r["conclusion"] not in PASSING]
    if failed:
        return "fail", failed
    return "pass", [f'{r["name"]}: {r["conclusion"]}' for r in others]


def check_runs(repo: str, sha: str, token: str) -> list[dict]:
    """Read every latest check run on the commit, page by page."""
    runs, page = [], 1
    while True:
        request = urllib.request.Request(
            f"https://api.github.com/repos/{repo}/commits/{sha}/check-runs"
            f"?filter=latest&per_page=100&page={page}",
            headers={"Authorization": f"Bearer {token}", "Accept": "application/vnd.github+json"},
        )
        with urllib.request.urlopen(request, timeout=30) as response:
            batch = json.load(response)["check_runs"]
        runs += batch
        if len(batch) < 100:
            return runs
        page += 1


def main() -> None:
    repo, sha, token = os.environ["REPO"], os.environ["SHA"], os.environ["GH_TOKEN"]
    own_name = os.environ.get("OWN_NAME", "ci-gate")
    deadline = time.monotonic() + float(os.environ.get("WAIT_SECONDS", "2400"))
    time.sleep(float(os.environ.get("FIRST_WAIT_SECONDS", "20")))  # let sibling workflows register
    while True:
        state, lines = verdict(check_runs(repo, sha, token), own_name)
        print(f"{state}: " + ", ".join(lines or ["no other checks"]), flush=True)
        if state == "pass":
            return
        if state == "fail" or time.monotonic() > deadline:
            sys.exit(1)
        time.sleep(30)


if __name__ == "__main__":
    main()
