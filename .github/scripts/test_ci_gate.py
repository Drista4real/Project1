import unittest

from ci_gate import verdict


def run(name, status="completed", conclusion="success"):
    return {"name": name, "status": status, "conclusion": conclusion}


class VerdictTest(unittest.TestCase):
    def test_waits_while_another_check_runs(self):
        self.assertEqual(verdict([run("ci-gate", "in_progress", None), run("backend-e2e", "in_progress", None)], "ci-gate"),
                         ("wait", ["backend-e2e"]))

    def test_fails_on_failure_or_cancel(self):
        state, lines = verdict([run("a"), run("b", conclusion="failure"), run("c", conclusion="cancelled")], "ci-gate")
        self.assertEqual((state, lines), ("fail", ["b: failure", "c: cancelled"]))

    def test_timed_out_and_action_required_fail(self):
        for conclusion in ("timed_out", "action_required", "stale", None):
            self.assertEqual(verdict([run("a", conclusion=conclusion)], "ci-gate")[0], "fail")

    def test_passes_with_skipped_or_no_other_checks(self):
        self.assertEqual(verdict([run("a"), run("b", conclusion="skipped")], "ci-gate")[0], "pass")
        self.assertEqual(verdict([run("ci-gate", "in_progress", None)], "ci-gate"), ("pass", []))


if __name__ == "__main__":
    unittest.main()
