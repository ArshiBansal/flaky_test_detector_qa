import unittest

from flaky_test_detector.core import DetectionRun, TestSummary as ResultSummary
from flaky_test_detector.report import render_report


class ReportTests(unittest.TestCase):
    def test_report_contains_classification_counts_and_escapes_test_names(self):
        summary = ResultSummary(
            "<script>alert(1)</script>", "", "<script>", passed=1, failed=1
        )
        run = DetectionRun("session", 12, 2, 2, {summary.test_id: summary})

        report = render_report(run)

        self.assertIn("Flaky Test Detection Report", report)
        self.assertIn("Flaky", report)
        self.assertIn("&lt;script&gt;", report)
        self.assertNotIn("<td><script>", report)
        self.assertIn("50.0%", report)

    def test_incomplete_report_explains_execution_error(self):
        run = DetectionRun("session", 12, 2, 1, execution_error="pytest timed out")
        report = render_report(run)
        self.assertIn("Status: Incomplete", report)
        self.assertIn("pytest timed out", report)


if __name__ == "__main__":
    unittest.main()
