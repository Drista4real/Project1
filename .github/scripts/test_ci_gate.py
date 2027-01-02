"""Regression tests for early success, path selection and late registration."""

import io
import json
import os
import unittest
from unittest.mock import patch

import yaml

import ci_gate as gate

D8 = ("d8", gate.ACTIONS)
BACKEND = ("backend-e2e", gate.ACTIONS)


def run(check, result="success"):
    name, app = check
    return {
        "name": name,
        "app": {"id": app},
        "status": "completed" if result else "in_progress",
        "conclusion": result,
    }


class GateTest(unittest.TestCase):
    def test_gate_workflow_runs_on_every_pr(self):
        config = (gate.WORKFLOWS / "ci-gate.yml").read_text(encoding="utf-8")
        workflow = yaml.load(config, Loader=yaml.BaseLoader)
        self.assertEqual(workflow["on"], {"pull_request": ""})
        self.assertIn("ci-gate", workflow["jobs"])
        self.assertEqual(workflow["permissions"]["pull-requests"], "read")

    def test_empty_or_self_only_never_passes(self):
        for runs in ([], [run(("ci-gate", gate.ACTIONS), None)]):
            self.assertEqual(gate.verdict(runs, {gate.SONAR})[0], "wait")

    def test_docs_only_still_requires_sonar(self):
        self.assertEqual(gate.required_checks({"docs/TESTING.md"}), {gate.SONAR})

    def test_paths_cover_overlapping_workflows_and_matrix_gate(self):
        expected = {gate.SONAR, BACKEND, ("dataset-tests", gate.ACTIONS)}
        self.assertEqual(gate.required_checks({"data/taxonomy/x/y"}), expected)
        self.assertEqual(
            gate.required_checks({"frontend/supabase/a.sql"}),
            {gate.SONAR, BACKEND, D8, ("flutter-checks", gate.ACTIONS),
             ("Selenium browser gate", gate.ACTIONS)},
        )

    def test_failed_selenium_gate_rejects_the_pr(self):
        terminal = ("Selenium browser gate", gate.ACTIONS)
        required = gate.required_checks({"tests/browser/run.py"})
        self.assertIn(terminal, required)
        state, reasons = gate.verdict([run(gate.SONAR), run(terminal, "failure")], required)
        self.assertEqual(state, "fail")
        self.assertIn("Selenium browser gate: failure", reasons)

    def test_tc15_is_required_in_addition_to_browser_smoke(self):
        terminal = ("tc15", gate.ACTIONS)
        required = gate.required_checks({"tests/browser/tc15/test_tc15.py"})
        others = {gate.SONAR, D8, ("Selenium browser gate", gate.ACTIONS)}
        self.assertEqual(required, others | {terminal})
        self.assertEqual(gate.required_checks({".github/workflows/tv4-tc15.yml"}),
                         {gate.SONAR, terminal})
        results = [run(check) for check in others]
        self.assertEqual(gate.verdict(results, required)[0], "wait")
        self.assertEqual(gate.verdict(results + [run(terminal, "failure")], required)[0], "fail")
        self.assertEqual(gate.verdict(results + [run(terminal)], required)[0], "pass")

    def test_d8_required_for_transaction_changes(self):
        for path in ("frontend/lib/features/ledger/page.dart", "backend/app/api/v1/endpoints/transactions.py",
                     "tests/browser/d8/test_d8.py", ".github/workflows/tv4-d8.yml"):
            with self.subTest(path=path):
                required = gate.required_checks({path})
                self.assertIn(D8, required)
                other = [run(c) for c in required - {D8}]
                self.assertEqual(gate.verdict(other, required)[0], "wait")
                self.assertEqual(gate.verdict(other + [run(D8, "failure")], required)[0], "fail")
                self.assertEqual(gate.verdict(other + [run(D8)], required)[0], "pass")

    def test_performance_only_if_workflow_is_installed(self):
        expected = {gate.SONAR}
        if (gate.WORKFLOWS / "performance.yml").exists():
            expected.add(("k6-baseline", gate.ACTIONS))
        self.assertEqual(gate.required_checks({"tests/performance/scenario.js"}), expected)

    def test_renames_and_incomplete_api_responses(self):
        with patch.object(gate, "pages", return_value=[
            {"filename": "demo.py", "previous_filename": "backend/demo.py"}
        ]):
            self.assertEqual(gate.changed_paths(1, 1), {"demo.py", "backend/demo.py"})
            with self.assertRaises(ValueError):
                gate.changed_paths(1, 2)

    def test_invalid_event_data_stops_before_request(self):
        with patch.object(gate, "pages") as fetch:
            for number, sha in (("abc", "a" * 40), ("1", "invalid"), ("0", "a" * 40)):
                with patch.dict(os.environ, PR_NUMBER=number, CHANGED_FILES="1", HEAD_SHA=sha):
                    with self.assertRaises(ValueError):
                        gate.main()
            fetch.assert_not_called()

    def test_missing_busy_or_wrong_app_cannot_pass(self):
        for extra in ([], [run(BACKEND, None)], [run(("backend-e2e", 1))]):
            self.assertEqual(gate.verdict([run(gate.SONAR), *extra], {gate.SONAR, BACKEND})[0],
                             "wait")

    def test_failure_cancel_timeout_and_skipped_required_jobs(self):
        for result in ("failure", "cancelled", "timed_out", "action_required", "stale",
                       "skipped", "neutral"):
            with self.subTest(result=result):
                self.assertEqual(gate.verdict([run(BACKEND, result)], {BACKEND})[0], "fail")
        self.assertEqual(gate.verdict([run(gate.SONAR), run(BACKEND, "failure")],
                                      {gate.SONAR})[0], "fail")

    def test_late_job_must_succeed_and_stabilise(self):
        sonar = run(gate.SONAR)
        done = [sonar, run(BACKEND)]
        with patch.object(gate.time, "sleep"), patch.object(gate, "pages", side_effect=[
            [], [sonar], [sonar, run(BACKEND, None)], done, done,
        ]) as fetch:
            gate.wait_for_checks("sha", {gate.SONAR, BACKEND})
            self.assertEqual(fetch.call_count, 5)

    def test_extra_failure_on_confirmation_poll(self):
        with patch.object(gate.time, "sleep"), patch.object(gate, "pages", side_effect=[
            [run(gate.SONAR)], [run(gate.SONAR), run(BACKEND, "failure")],
        ]), self.assertRaises(SystemExit):
            gate.wait_for_checks("sha", {gate.SONAR})

    def test_no_checks_timeout(self):
        with patch.object(gate.time, "sleep"), patch.object(gate.time, "monotonic",
                side_effect=[0, 0, 31]), patch.object(gate, "pages", return_value=[]):
            with self.assertRaisesRegex(SystemExit, "Timed out"):
                gate.wait_for_checks("sha", {gate.SONAR}, timeout=30)

    def test_second_page_is_checked(self):
        pages = [{"check_runs": [run(gate.SONAR)] * 100},
                 {"check_runs": [run(BACKEND, "cancelled")]}]
        replies = [io.BytesIO(json.dumps(data).encode()) for data in pages]
        with patch.dict(os.environ, GITHUB_REPOSITORY="test/project", GH_TOKEN="fake"), \
                patch.object(gate.urllib.request, "urlopen", side_effect=replies):
            runs = list(gate.pages("commits/abc/check-runs?filter=latest", "check_runs"))
            self.assertEqual(gate.verdict(runs, {gate.SONAR})[0], "fail")


if __name__ == "__main__":
    unittest.main()
