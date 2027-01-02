"""Offline verifier, separate from run.py. Exit 0 means evidence is consistent."""

import csv
import json
import re
import sys
import xml.etree.ElementTree as ET
from collections import Counter
from hashlib import sha256
from pathlib import Path


def verify(folder):
    def require(ok, detail):
        if not ok:
            raise ValueError(detail)

    hashes = (folder / "SHA256SUMS.txt").read_text().splitlines()
    checks = {line[66:]: line[:64] for line in hashes}
    actual = {
        p.relative_to(folder).as_posix(): sha256(p.read_bytes()).hexdigest()
        for p in folder.rglob("*")
        if p.is_file() and p.name != "SHA256SUMS.txt"
    }
    require(
        checks == actual and len(hashes) == len(checks),
        "Files changed, missing or added",
    )
    meta = json.loads((folder / "run.json").read_text(encoding="utf8"))
    require(re.fullmatch(r"[0-9a-f]{40}", meta["app"]), "Invalid commit SHA")
    require(meta["apk_sha256"] == meta["installed_sha256"], "APK mismatch")
    require(meta["cases"] == list(range(1, 11)), "Not a full run")
    names = [f"UI05-{n:02}" for n in meta["cases"]]
    junit = ET.parse(folder / "junit.xml").getroot()
    with (folder / "results.csv").open(encoding="utf-8-sig", newline="") as stream:
        csv_rows = list(csv.DictReader(stream))
    require([row["ID"] for row in csv_rows] == names, "Wrong CSV case IDs")
    require([case.get("name") for case in junit] == names, "Wrong JUnit case IDs")
    counts = Counter()
    for case, row in zip(junit, csv_rows):
        name = row["ID"]
        path = folder / name
        rec = json.loads((path / "record.json").read_text(encoding="utf8"))
        require(rec["case"] == name and rec["app"] == meta["app"], name)
        require(any(path.glob("*.png")), name + " lacks a screenshot")
        status = (
            "Failed"
            if case.find("failure") is not None
            else "Error"
            if case.find("error") is not None
            else "Passed"
        )
        require(status == row["B8.1"] == rec["status"], name + " inconsistent result")
        require(
            status != "Error" and case.find("skipped") is None,
            name + " did not execute",
        )
        counts[status] += 1
        for key in ("before", "after"):
            state = rec[key]
            require(
                state["match"] and state["api"] == state["sql"], name + " API vs DB"
            )
        require(
            rec["before"]["api"]["balance"] == 100000
            and not rec["before"]["api"]["rows"],
            name,
        )
        if name != "UI05-04":
            require(rec["before"] == rec["after"], name + " changed the ledger")
        else:
            saved = rec["after"]["api"]
            require(
                saved["balance"] == 40000
                and len(saved["rows"]) == 1
                and saved["rows"][0][1:] == [60000, "expense"],
                name + " wrong amount",
            )
    final = json.loads((folder / "final.json").read_text(encoding="utf8"))
    require(final == rec["before"], "Wallet not reset")
    require(
        int(junit.get("failures")) == counts["Failed"]
        and int(junit.get("tests")) == 10,
        "JUnit totals",
    )
    print("Verified", len(checks), "files, 20 API/SQL checkpoints,", dict(counts))


if __name__ == "__main__":
    verify(Path(sys.argv[1]))
