import unittest

from flaky_test_detector.core import (
    DetectionRun,
    RunDetail,
    SessionHistory,
    TestResult as ResultRecord,
    TestSummary as ResultSummary,
)
from flaky_test_detector.report import historical_status, render_report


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
        self.assertIn("<th>Observation status</th>", report)
        self.assertIn("<th>Missing runs</th>", report)
        self.assertIn("No prior session", report)

    def test_report_compares_current_classification_with_previous_session(self):
        current = ResultSummary("suite::test", "suite", "test", passed=1, failed=1)
        previous = ResultSummary("suite::test", "suite", "test", failed=2)
        run = DetectionRun(
            "current",
            12,
            2,
            2,
            {current.test_id: current},
            comparison_session_id="previous",
            previous_summaries={previous.test_id: previous},
        )

        self.assertIn("Newly flaky", render_report(run))

        recovered = ResultSummary("suite::test", "suite", "test", passed=2)
        run.summaries = {recovered.test_id: recovered}
        run.previous_summaries = {current.test_id: current}
        self.assertIn("Recovered", render_report(run))

        run.summaries = {previous.test_id: previous}
        run.previous_summaries = {previous.test_id: previous}
        self.assertIn("Consistently failing", render_report(run))

    def test_broken_test_that_becomes_stable_is_reported_as_recovered(self):
        current = ResultSummary("suite::test", "suite", "test", passed=2)
        previous = ResultSummary("suite::test", "suite", "test", failed=2)
        run = DetectionRun(
            "current",
            12,
            2,
            2,
            {current.test_id: current},
            comparison_session_id="previous",
            previous_summaries={previous.test_id: previous},
        )

        self.assertEqual(historical_status(run, current), "Recovered")

    def test_broken_classification_is_newly_failing_after_nonfailing_history(self):
        run = DetectionRun("current", 12, 2, 2, comparison_session_id="previous")
        current = ResultSummary("suite::test", "suite", "test", failed=2)

        for previous in (
            ResultSummary("suite::test", "suite", "test", passed=2),
            ResultSummary(
                "suite::test",
                "suite",
                "test",
                passed=1,
                failed=1,
                minimum_observations=3,
            ),
        ):
            with self.subTest(previous=previous.classification):
                run.previous_summaries = {previous.test_id: previous}
                self.assertEqual(historical_status(run, current), "Newly failing")

    def test_broken_classification_preserves_failing_history_statuses(self):
        run = DetectionRun("current", 12, 2, 2, comparison_session_id="previous")
        current = ResultSummary("suite::test", "suite", "test", failed=2)
        previously_flaky = ResultSummary(
            "suite::test", "suite", "test", passed=1, failed=1
        )
        previously_broken = ResultSummary("suite::test", "suite", "test", failed=2)

        run.previous_summaries = {previously_flaky.test_id: previously_flaky}
        self.assertEqual(historical_status(run, current), "Still failing")

        run.previous_summaries = {previously_broken.test_id: previously_broken}
        self.assertEqual(historical_status(run, current), "Consistently failing")

    def test_invalid_environment_metadata_is_reported_without_crashing(self):
        for metadata in (
            [],
            {"nested": {"value": "invalid"}},
            {"number": 1},
        ):
            with self.subTest(metadata=metadata):
                run = DetectionRun("session", 12, 1, 1, environment=metadata)

                report = render_report(run)

                self.assertIn("Invalid environment metadata", report)
                self.assertIn("string keys and string values", report)

    def test_previous_flaky_test_that_is_not_evaluated_is_not_marked_insufficient_data(self):
        current = ResultSummary("suite::test", "suite", "test")
        previous = ResultSummary("suite::test", "suite", "test", passed=1, failed=1)
        run = DetectionRun(
            "current",
            12,
            2,
            2,
            {current.test_id: current},
            comparison_session_id="previous",
            previous_summaries={previous.test_id: previous},
        )

        self.assertEqual(historical_status(run, current), "Not evaluated")

    def test_incomplete_report_explains_execution_error(self):
        run = DetectionRun("session", 12, 2, 1, execution_error="pytest timed out")
        report = render_report(run)
        self.assertIn("Status: Incomplete", report)
        self.assertIn("pytest timed out", report)

    def test_report_shows_missing_run_count_and_no_observation_edge(self):
        summary = ResultSummary("suite::test", "suite", "test", passed=1)
        run = DetectionRun("session", 12, 2, 2, {summary.test_id: summary})

        report = render_report(run)

        self.assertIn("Intermittently Missing", report)
        self.assertIn("<td>1/2</td>", report)

        empty_run = DetectionRun("empty", 12, 1, 1)
        empty_report = render_report(empty_run)
        self.assertIn("No test results were collected across 1 completed runs", empty_report)

    def test_report_shows_escaped_failure_details_and_seeded_replay_command(self):
        test_id = "test_suite::test_fails"
        summary = ResultSummary(test_id, "test_suite", "test_fails", failed=1)
        failure = ResultRecord(
            test_id,
            "test_suite",
            "test_fails",
            "failed",
            0.1,
            "<AssertionError>bad result</AssertionError>",
            node_id="C:\\project root\\tests\\test_suite.py::test_fails",
        )
        run = DetectionRun(
            "session",
            12,
            1,
            1,
            {test_id: summary},
            suite_path="C:\\project root\\tests\\test_suite.py",
            run_details=[RunDetail(1, 57, 1, [failure])],
            environment={
                "python_executable": "C:\\project root\\.venv\\Scripts\\python.exe",
                "working_directory": "C:\\project root",
            },
        )

        report = render_report(run)

        self.assertIn("Run 1 · seed 57", report)
        self.assertIn("&lt;AssertionError&gt;bad result&lt;/AssertionError&gt;", report)
        self.assertNotIn("<AssertionError>", report)
        self.assertIn("flaky run", report)
        self.assertIn("--seed 57", report)
        self.assertIn("--python", report)
        self.assertIn("--cwd", report)
        self.assertIn("test_suite.py::test_fails", report)

    def test_report_compares_dependency_fingerprints_and_shows_manifests(self):
        previous = SessionHistory(
            "previous",
            "2026-12-30T00:00:00+00:00",
            environment={
                "dependency_fingerprint": "old-fingerprint",
                "dependency_manifest_json": '["old-lib==1", "pytest==8.0"]',
            },
        )
        run = DetectionRun(
            "current",
            12,
            1,
            1,
            history=[previous],
            environment={
                "dependency_fingerprint": "new-fingerprint",
                "dependency_manifest_json": '["new-lib==2", "pytest==9.0"]',
            },
        )

        report = render_report(run)

        self.assertIn("Dependency versions differ from the prior session", report)
        self.assertIn("old-fingerprint", report)
        self.assertIn("new-fingerprint", report)
        self.assertIn("pytest==8.0", report)
        self.assertIn("pytest==9.0", report)
        self.assertIn("Added: new-lib==2", report)
        self.assertIn("Removed: old-lib==1", report)
        self.assertIn("Changed: pytest: 8.0 -&gt; 9.0", report)


if __name__ == "__main__":
    unittest.main()
