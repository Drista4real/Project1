"""Offline tests for the two TC15 fixtures and the evidence checks."""

import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import ci


class BrowserDependenciesTest(unittest.TestCase):
    def test_locked_versions_match_browser_suite(self):
        folder = Path(__file__).resolve().parent
        direct = (folder.parent / "requirements.txt").read_text().splitlines()
        locked = (folder / "requirements.lock").read_text().splitlines()
        pins = {line.split()[0] for line in locked if "==" in line and not line.startswith("#")}
        for line in direct:
            pin = line.split("#")[0].strip()
            if pin:
                self.assertIn(pin, pins, "Regenerate the TC15 lock with uv pip compile")


class SetupTest(unittest.TestCase):
    @patch.dict(os.environ, {}, clear=True)
    def test_independent_fixtures(self):
        accounts = [("a@example.test", "one", 11), ("b@example.test", "two", 12)]
        with patch.object(ci, "create_account", side_effect=accounts) as create:
            ci.prepare_accounts("stub")
        self.assertEqual(create.call_count, 2)
        self.assertEqual(os.environ["TV4_EMAIL"], "a@example.test")
        self.assertEqual(os.environ["TV4_EMAIL_2"], "b@example.test")

    @patch.dict(os.environ, {}, clear=True)
    def test_reused_wallet_is_rejected(self):
        accounts = [("a@example.test", "one", 11), ("b@example.test", "two", 11)]
        with patch.object(ci, "create_account", side_effect=accounts), self.assertRaises(ValueError):
            ci.prepare_accounts("stub")


class EvidenceTest(unittest.TestCase):
    def setUp(self):
        root = tempfile.TemporaryDirectory()
        self.addCleanup(root.cleanup)
        self.path = Path(root.name)
        self.xml = self.path / "junit.xml"
        self.xml.write_text('<testsuite><testcase name="test_tc15[1]"/>'
                            '<testcase name="test_tc15[2]"/></testsuite>')
        for attempt in (1, 2):
            folder = self.path / f"run-{attempt}"
            folder.mkdir()
            (folder / "state.log").write_text("0 100000\n1 40000\n1 40000\n0 100000\n0 100000\n")
            for shot in ("01-home", "02-saved", "03-reload", "04-restored"):
                (folder / f"{shot}.png").write_bytes(b"x" * 1024)

    def test_two_complete_journeys(self):
        self.assertEqual([r["attempt"] for r in ci.verify_runs(self.path)], [1, 2])

    def test_skipped_and_duplicate_cases_do_not_count(self):
        for case in ('<testcase name="test_tc15[2]"><skipped/></testcase>',
                     '<testcase name="test_tc15[1]"/>'):
            self.xml.write_text('<testsuite><testcase name="test_tc15[1]"/>' + case + '</testsuite>')
            with self.assertRaises(ValueError):
                ci.verify_runs(self.path)

    def test_missing_screenshot(self):
        (self.path / "run-2/04-restored.png").unlink()
        with self.assertRaises((ValueError, FileNotFoundError)):
            ci.verify_runs(self.path)

    def test_balance_must_survive_reload(self):
        (self.path / "run-1/state.log").write_text("0 100000\n1 40000\n1 100000\n0 100000\n0 100000\n")
        with self.assertRaises(ValueError):
            ci.verify_runs(self.path)
