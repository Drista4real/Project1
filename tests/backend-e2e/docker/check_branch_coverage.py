"""Fail unless backend branch coverage is strictly above the agreed threshold.

``coverage report --fail-under=90`` would accept exactly 90%, but the course
requires more than 90%. This gate reads the integer counts from coverage.py's
JSON report, so a rounded percentage can never pass by accident.
"""

import argparse
import json
from fractions import Fraction
from pathlib import Path


def branch_ratio(report: dict) -> tuple[int, int]:
    """Return covered and total branches from a coverage.py JSON report."""
    totals = report["totals"]
    return int(totals["covered_branches"]), int(totals["num_branches"])


def passes(covered: int, total: int, threshold: Fraction) -> bool:
    """Return whether covered / total is strictly greater than the threshold."""
    return total > 0 and Fraction(covered, total) > threshold


def main() -> None:
    """Print the measured ratio and exit non-zero below or at the threshold."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("report", type=Path)
    parser.add_argument("--above", type=Fraction, default=Fraction(90))
    args = parser.parse_args()
    covered, total = branch_ratio(json.loads(args.report.read_text(encoding="utf-8")))
    threshold = args.above / 100
    percent = 100 * covered / total if total else 0.0
    print(f"Branch coverage: {covered}/{total} = {percent:.2f}% (required > {args.above}%)")
    if not passes(covered, total, threshold):
        raise SystemExit(1)


if __name__ == "__main__":
    main()
