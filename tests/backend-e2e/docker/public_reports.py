"""Publish test counts and coverage, never raw test output or container logs."""

import json
import re
import shutil
import sys
import xml.etree.ElementTree as ET
from pathlib import Path


def junit(source: Path, target: Path, secrets: list[str]) -> None:
    # A failed assertion can embed an entire response, SQL or connection URI.
    # Rebuild from a small allowlist instead of guessing every possible format.
    allowed = {"testsuites", "testsuite", "testcase", "error", "failure", "skipped"}
    fields = {"tests", "errors", "failures", "skipped", "disabled", "time",
              "timestamp", "classname", "name", "assertions"}

    def copy_node(node):
        clean = ET.Element(node.tag)
        for key, value in node.attrib.items():
            if key not in fields:
                continue
            for secret in secrets:
                value = value.replace(secret, "[redacted]")
            value = re.sub(r"(?i)\S+@\S+|\beyJ[\w.-]+|\bbearer\s+\S+", "[redacted]", value)
            if re.search(r"(?i)(password|token|secret|authorization|api[_-]?key)\W*[:=]", value):
                value = "[redacted]"
            clean.set(key, value)
        for child in node:
            if child.tag in allowed:
                clean.append(copy_node(child))
        return clean

    root = ET.parse(source).getroot()
    if root.tag not in {"testsuite", "testsuites"}:
        raise ValueError("Unexpected JUnit report")
    target.parent.mkdir(parents=True, exist_ok=True)
    ET.ElementTree(copy_node(root)).write(target, encoding="utf-8", xml_declaration=True)


def publish(raw: Path, public: Path, env: Path) -> None:
    secrets = [v for line in env.read_text().splitlines()
               for k, _, v in [line.partition("=")] if k.startswith("TEST_") and v]
    for pattern in ("failsafe-reports/TEST-*.xml", "backend-reports/backend.xml",
                    "postman-reports/postman.xml"):
        for source in raw.glob(pattern):
            junit(source, public / source.relative_to(raw), secrets)

    # coverage.py produces source-only reports in a separate checks container.
    coverage = raw / "backend-reports/coverage.json"
    if coverage.exists():
        json.loads(coverage.read_bytes())
        (public / "backend-reports").mkdir(parents=True, exist_ok=True)
        shutil.copyfile(coverage, public / "backend-reports/coverage.json")
    html = raw / "backend-reports/coverage-html"
    if html.is_dir():
        shutil.copytree(html, public / "backend-reports/coverage-html", symlinks=True)
    for path in public.rglob("*"):
        if path.is_symlink() or (path.is_file() and any(
                secret.encode() in path.read_bytes() for secret in secrets)):
            raise ValueError("Unsafe report, refusing publication")


if __name__ == "__main__":
    publish(Path(sys.argv[1]), Path(sys.argv[2]), Path(".env.ci"))
