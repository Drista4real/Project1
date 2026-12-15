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

    def test_partial_java_xml_keeps_other_reports_and_records_only_the_path(self):
        with tempfile.TemporaryDirectory() as tmp:
            raw, public, env = (Path(tmp) / n for n in ("source", "public", "env"))
            env.write_text("TEST_DB_PASSWORD=fixture-value\n")
            java = raw / "failsafe-reports"
            java.mkdir(parents=True)
            (java / "TEST-cut.xml").write_text('<testsuite><testcase name="private')
            (java / "TEST-good.xml").write_text('<testsuite tests="1"/>')
            backend = raw / "backend-reports"
            backend.mkdir()
            (backend / "backend.xml").write_text("<testsuites/>")
            (backend / "coverage.json").write_text("{}")
            publish(raw, public, env)
            self.assertEqual((public / "run.txt").read_text(),
                             "skipped_junit=failsafe-reports/TEST-cut.xml\n")
            self.assertFalse((public / "failsafe-reports/TEST-cut.xml").exists())
            self.assertTrue((public / "failsafe-reports/TEST-good.xml").is_file())
            self.assertTrue((public / "backend-reports/backend.xml").is_file())
            self.assertEqual((public / "backend-reports/coverage.json").read_text(), "{}")

    def test_no_usable_xml_still_produces_a_sanitized_diagnostic(self):
        with tempfile.TemporaryDirectory() as tmp:
            raw, public, env = (Path(tmp) / n for n in ("source", "public", "env"))
            env.write_text("TEST_DB_PASSWORD=fixture-value\n")
            java = raw / "failsafe-reports"
            java.mkdir(parents=True)
            (java / "TEST-fixture-value.xml").write_text("<unexpected/>")
            publish(raw, public, env)
            self.assertEqual((public / "run.txt").read_text(),
                             "skipped_junit=failsafe-reports/TEST-[redacted].xml\n")
            self.assertFalse(list(public.rglob("*.xml")))

    def test_future_credentials_without_test_prefix_are_also_protected(self):
        with tempfile.TemporaryDirectory() as tmp:
            raw, public, env = (Path(tmp) / n for n in ("source", "public", "env"))
            env.write_text("GITHUB_ACTIONS=true\nE2E_LOCAL=false\nNEW_KEY=future-value\n")
            suite = raw / "backend-reports"
            suite.mkdir(parents=True)
            (suite / "backend.xml").write_text('<testsuite name="future-value"/>')
            (suite / "coverage.json").write_text('{"flag":true,"other":false}')
            publish(raw, public, env)
            self.assertEqual(ET.parse(public / "backend-reports/backend.xml").getroot().get("name"),
                             "[redacted]")
            (suite / "coverage.json").write_text('{"example":"future-value"}')
            with self.assertRaises(ValueError):
                publish(raw, public, env)

    def test_reject_disposable_value_in_coverage(self):
        with tempfile.TemporaryDirectory() as tmp:
            raw, public, env = (Path(tmp) / n for n in ("raw", "out", "env"))
            env.write_text("TEST_JWT_SECRET=fixture-value\n")
            (raw / "backend-reports").mkdir(parents=True)
            (raw / "backend-reports/coverage.json").write_text('{"example":"fixture-value"}')
            with self.assertRaises(ValueError):
                publish(raw, public, env)
