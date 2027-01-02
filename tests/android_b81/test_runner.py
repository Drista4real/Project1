"""Offline regression tests. No emulator, Docker, or shared accounts."""
import csv
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch
from xml.etree import ElementTree as ET

import run
from fixture import Wallet

EMPTY = {"api": {"balance": 100000, "rows": []}}
DUPLICATE = {"api": {"balance": -20000, "rows": [[1, 60000, "expense"], [2, 60000, "expense"]]}}


class RunnerTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.out = Path(tmp.name)
        self.wallet = Mock(spec=Wallet)
        self.runner = run.Runner(self.out, None, self.wallet, Mock(events=[]), "b" * 40)

    def reports(self, records):
        run.export(self.out, records)
        with (self.out / "results.csv").open(encoding="utf-8-sig", newline="") as stream:
            rows = list(csv.DictReader(stream))
        junit = ET.parse(self.out / "junit.xml").getroot()
        self.assertEqual(len(rows), len(records))
        self.assertEqual(len(junit), len(records))
        for rec, row, case in zip(records, rows, junit):
            saved = json.loads((self.out / rec["case"] / "record.json").read_text(encoding="utf8"))
            self.assertEqual(saved, rec)
            self.assertEqual(saved["app"], "b" * 40)
            self.assertEqual(row["B8.1"], rec["status"])
            self.assertEqual(row["Ghi chú"], rec["message"])
            self.assertEqual(case[0].get("message"), rec["message"])

    def test_duplicate_save_cannot_hide_cleanup_failure(self):
        self.wallet.state.side_effect = [EMPTY, DUPLICATE]
        self.wallet.cleanup.side_effect = lambda state: Wallet.cleanup(self.wallet, state)
        self.runner.ui04 = Mock()
        rec = self.runner.case(4)
        self.assertEqual(rec["status"], "Failed")
        self.assertIn("Unexpected transaction", rec["message"])
        self.assertIn("Expected exactly one", rec["message"])
        self.reports([rec])

    @patch("run.screen")
    @patch("run.dump", return_value=[])
    def test_dirty_wallet_blocks_next_case_without_deletion(self, *_):
        self.wallet.state.side_effect = [EMPTY, DUPLICATE, DUPLICATE, DUPLICATE]
        self.runner.ui03 = Mock()
        self.runner.ui04 = Mock()
        records = [self.runner.case(n) for n in (3, 4)]
        self.runner.ui04.assert_not_called()
        self.wallet.cleanup.assert_not_called()
        self.assertIn("Wallet was not reset", records[1]["message"])
        self.reports(records)

    @patch("run.screen", side_effect=RuntimeError("ADB offline"))
    @patch("run.dump", side_effect=RuntimeError("ADB offline"))
    def test_device_and_snapshot_errors_retain_original_failure(self, *_):
        self.wallet.state.side_effect = [EMPTY, OSError("API offline")]
        self.runner.ui01 = Mock(side_effect=AssertionError("original failure"))
        rec = self.runner.case(1)
        self.assertEqual(rec["status"], "Error")
        for text in ("original failure", "screenshot", "UI dump", "API offline"):
            self.assertIn(text, rec["message"])
        self.reports([rec])

    def test_interruption_exports_already_completed_cases(self):
        root = self.out / "partial"
        apk = self.out / "test.apk"
        apk.write_bytes(b"fake")
        sha = "c" * 40
        args = ["run.py", str(root), "--app-sha", sha, "--cases", "1,2"]
        self.wallet.state.return_value = EMPTY
        with (
            patch.object(sys, "argv", args),
            patch("run.subprocess.check_output", return_value=sha),
            patch("run.APK", apk),
            patch("run.Emulator"),
            patch("run.shell", side_effect=["35", "package:app", run.sha256(b"fake").hexdigest(),
                                           "", "", "Success", ""]),
            patch("run.serve"),
            patch("run.Wallet", return_value=self.wallet),
            patch("run.start"),
            patch("run.login"),
            patch.object(run.Runner, "ui01"),
            patch.object(run.Runner, "ui02", side_effect=KeyboardInterrupt),
            self.assertRaises(KeyboardInterrupt),
        ):
            run.main()
        self.assertEqual(json.loads((root / "run.json").read_text())["app"], sha)
        self.assertEqual(ET.parse(root / "junit.xml").getroot()[0].get("name"), "UI05-01")
        self.assertIn("UI05-01", (root / "results.csv").read_text(encoding="utf-8-sig"))

    @patch("run.time.sleep")
    @patch("run.time.monotonic", side_effect=[0, 1.35, 4.1])
    @patch("run.dump", side_effect=[[], [], [{"text": "Chưa lưu"}]])
    @patch("run.click")
    @patch("run.quick")
    def test_slow_draft_is_still_a_first_tap(self, quick, click, *_):
        self.runner.fill = Mock()
        self.runner.snap = Mock()
        self.runner.card = Mock()
        self.runner.rec = {}
        self.runner.srv.events = [{"method": "POST", "path": "/text", "status": 200}]
        self.runner.ui02()
        click.assert_called_once()
        self.assertTrue(self.runner.rec["first_tap_opened"])


if __name__ == "__main__":
    unittest.main()
