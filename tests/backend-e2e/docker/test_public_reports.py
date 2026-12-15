import tempfile
import unittest
import xml.etree.ElementTree as ET
from pathlib import Path

from public_reports import publish


class PublicReportsTest(unittest.TestCase):
    def test_omit_payloads_keep_test_results_and_coverage(self):
        with tempfile.TemporaryDirectory() as tmp:
            raw, public, env = (Path(tmp) / n for n in ("source", "public", "env"))
            env.write_text("TEST_DB_PASSWORD=fixture-value\n")
            suite = raw / "backend-reports"
            suite.mkdir(parents=True)
            (raw / "containers.log").write_text("ALTER ROLE example PASSWORD 'fixture-value'")
            (suite / "backend.xml").write_text(
                '<testsuite tests="2" failures="1"><properties><property value="private"/>'
                '</properties><testcase name="accept"/><testcase name="reject fixture-value '
                'test@example.invalid Bearer sample"><failure message="private">private</failure>'
                '<system-out>private</system-out></testcase></testsuite>'
            )
            (suite / "coverage.json").write_text("{}")
            publish(raw, public, env)
            self.assertFalse((public / "containers.log").exists())
            report = public / "backend-reports/backend.xml"
            self.assertNotRegex(report.read_text(), "private|fixture-value|sample|@")
            self.assertEqual(len(ET.parse(report).findall("testcase")), 2)
            self.assertEqual(len(ET.parse(report).findall("testcase/failure")), 1)
            self.assertEqual((public / "backend-reports/coverage.json").read_text(), "{}")

    def test_reject_disposable_value_in_coverage(self):
        with tempfile.TemporaryDirectory() as tmp:
            raw, public, env = (Path(tmp) / n for n in ("raw", "out", "env"))
            env.write_text("TEST_JWT_SECRET=fixture-value\n")
            (raw / "backend-reports").mkdir(parents=True)
            (raw / "backend-reports/coverage.json").write_text('{"example":"fixture-value"}')
            with self.assertRaises(ValueError):
                publish(raw, public, env)
