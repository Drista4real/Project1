"""Require strictly more than 90% of recorded Flutter lines to be hit."""

from pathlib import Path


REPORT = Path(__file__).resolve().parents[1] / "coverage" / "lcov.info"


def parse_line(row: str) -> tuple[int, int]:
    number, count, *_ = row[3:].split(",")
    if int(number) <= 0 or int(count) < 0:
        raise ValueError("Invalid LCOV line")
    return int(number), int(count)


def count_lines(report: str) -> tuple[int, int]:
    hits = {}
    source = None
    for row in report.splitlines():
        if row.startswith("SF:"):
            if source or not row[3:].strip():
                raise ValueError("Invalid or incomplete LCOV record")
            source = row[3:].replace("\\", "/")
        elif row.startswith("DA:"):
            if not source:
                raise ValueError("Missing LCOV source")
            number, count = parse_line(row)
            key = (source, number)
            hits[key] = hits.get(key, 0) + count
        elif row == "end_of_record":
            source = None
    if source or not hits:
        raise ValueError("Empty or truncated LCOV report")
    return sum(bool(n) for n in hits.values()), len(hits)


def check(report: str) -> bool:
    covered, total = count_lines(report)
    print(f"Flutter line coverage: {covered}/{total} = {100 * covered / total:.2f}% (required > 90%)")
    return 10 * covered > 9 * total


if __name__ == "__main__":
    if not check(REPORT.read_text(encoding="utf-8")):
        raise SystemExit(1)
