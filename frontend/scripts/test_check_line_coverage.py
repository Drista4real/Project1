import unittest

from check_line_coverage import check, count_lines


class CoverageTest(unittest.TestCase):
    def test_strict_threshold_even_when_rounded_to_ninety(self):
        def report(hit, total):
            lines = "".join(f"DA:{n},{int(n <= hit)}\n" for n in range(1, total + 1))
            return f"SF:lib/example.dart\n{lines}end_of_record\n"

        self.assertFalse(check(report(8, 10)))
        self.assertFalse(check(report(9, 10)))
        self.assertTrue(check(report(27001, 30000)))

    def test_duplicate_records_count_a_source_line_once(self):
        self.assertEqual(count_lines(
            "SF:a\nDA:1,0\nend_of_record\nSF:a\nDA:1,2\nend_of_record\n"
            "SF:b\nDA:1,0\nend_of_record\n"
        ), (1, 2))

    def test_reject_empty_broken_and_truncated_reports(self):
        for raw in ("", "DA:1,1\n", "SF:a\nDA:2,3", "SF:a\nDA:1,-1\nend_of_record"):
            with self.subTest(raw=raw), self.assertRaises(ValueError):
                count_lines(raw)
