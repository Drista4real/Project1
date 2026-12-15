"""Require strictly more than 90% of recorded Flutter lines to be hit."""

import sys
from pathlib import Path


def count_lines(report: str) -> tuple[int, int]:
    hits = set()
    lines = set()
    source = None
    for row in report.splitlines():
        if row.startswith("SF:"):
            if source or not row[3:].strip():
                raise ValueError("Invalid or incomplete LCOV record")
            source = row[3:].replace("\\", "/")
        elif row.startswith("DA:"):
            number, count, *_ = row[3:].split(",")
            if not source or int(number) <= 0 or int(count) < 0:
                raise ValueError("Invalid LCOV line")
            key = (source, int(number))
            lines.add(key)
            if int(count):
                hits.add(key)
        elif row == "end_of_record":
            source = None
    if source or not lines:
        raise ValueError("Empty or truncated LCOV report")
    return len(hits), len(lines)


def check(report: str) -> bool:
    covered, total = count_lines(report)
    print(f"Flutter line coverage: {covered}/{total} = {100 * covered / total:.2f}% (required > 90%)")
    return 10 * covered > 9 * total


if __name__ == "__main__":
    if not check(Path(sys.argv[1]).read_text(encoding="utf-8")):
        raise SystemExit(1)
