import tempfile
import unittest
from pathlib import Path

from flaky_test_detector.core import (
    TestResult as ResultRecord,
    TestSummary as ResultSummary,
    aggregate_results,
    parse_junit,
)


class ParseJUnitTests(unittest.TestCase):
    def test_reads_pass_fail_skip_and_escaped_output(self):
        xml = """<?xml version="1.0"?>
        <testsuites><testsuite>
          <testcase classname="suite.test_math" name="test_pass" time="0.25" />
          <testcase classname="suite.test_math" name="test_fail" time="1">
            <properties>
              <property name="flaky_test_node_id" value="/repo/test_math.py::test_fail" />
            </properties>
            <failure message="assertion failed">details</failure>
          </testcase>
          <testcase classname="suite.test_math" name="test_skip">
            <skipped message="not supported" />
          </testcase>
        </testsuite></testsuites>"""
        with tempfile.TemporaryDirectory() as temporary_directory:
            path = Path(temporary_directory) / "results.xml"
            path.write_text(xml, encoding="utf-8")
            results = parse_junit(path)

        self.assertEqual(
            [result.outcome for result in results], ["passed", "failed", "skipped"]
        )
        self.assertEqual(results[0].test_id, "suite.test_math::test_pass")
        self.assertEqual(results[0].duration, 0.25)
        self.assertEqual(results[1].message, "assertion failed\ndetails")
        self.assertEqual(results[1].node_id, "/repo/test_math.py::test_fail")
        self.assertEqual(results[2].message, "not supported")

    def test_accepts_namespaced_junit_xml(self):
        xml = """<testsuite xmlns="urn:junit">
          <testcase classname="suite" name="test_one" />
        </testsuite>"""
        with tempfile.TemporaryDirectory() as temporary_directory:
            path = Path(temporary_directory) / "namespaced.xml"
            path.write_text(xml, encoding="utf-8")
            results = parse_junit(path)
        self.assertEqual(len(results), 1)
        self.assertEqual(results[0].outcome, "passed")

    def test_duplicate_testcase_ids_are_collapsed_by_highest_severity(self):
        xml = """<testsuite>
          <testcase classname="suite" name="test_duplicate" time="0.25">
            <skipped message="first result" />
          </testcase>
          <testcase classname="suite" name="test_duplicate" time="0.75">
            <failure message="second result">details</failure>
          </testcase>
        </testsuite>"""
        with tempfile.TemporaryDirectory() as temporary_directory:
            path = Path(temporary_directory) / "duplicates.xml"
            path.write_text(xml, encoding="utf-8")
            results = parse_junit(path)

        self.assertEqual(len(results), 1)
        self.assertEqual(results[0].outcome, "failed")
        self.assertEqual(results[0].message, "second result\ndetails")
        self.assertEqual(results[0].duration, 1.0)

    def test_normalizes_invalid_and_non_finite_durations(self):
        xml = """<testsuite>
          <testcase classname="suite" name="not-a-number" time="invalid" />
          <testcase classname="suite" name="infinite" time="1e9999" />
          <testcase classname="suite" name="negative" time="-1" />
        </testsuite>"""
        with tempfile.TemporaryDirectory() as temporary_directory:
            path = Path(temporary_directory) / "durations.xml"
            path.write_text(xml, encoding="utf-8")
            results = parse_junit(path)

        self.assertEqual([result.duration for result in results], [0.0, 0.0, 0.0])


class AggregateResultsTests(unittest.TestCase):
    def test_classifies_tests_and_excludes_skips_from_failure_rate(self):
        runs = [
            [
                ResultRecord("stable", "suite", "stable", "passed", 0.1),
                ResultRecord("flaky", "suite", "flaky", "passed", 0.1),
                ResultRecord("broken", "suite", "broken", "failed", 0.1),
                ResultRecord("skipped", "suite", "skipped", "skipped", 0.1),
            ],
            [
                ResultRecord("stable", "suite", "stable", "skipped", 0.1),
                ResultRecord("flaky", "suite", "flaky", "failed", 0.1),
                ResultRecord("broken", "suite", "broken", "failed", 0.1),
                ResultRecord("skipped", "suite", "skipped", "skipped", 0.1),
            ],
            [ResultRecord("flaky", "suite", "flaky", "skipped", 0.1)],
        ]
        summaries = aggregate_results(runs)

        self.assertEqual(summaries["stable"].classification, "stable")
        self.assertEqual(summaries["flaky"].classification, "flaky")
        self.assertEqual(summaries["flaky"].failure_rate, 0.5)
        self.assertEqual(summaries["broken"].classification, "broken")
        self.assertEqual(summaries["skipped"].classification, "not evaluated")

    def test_no_observations_are_not_evaluated(self):
        self.assertEqual(aggregate_results([]), {})

    def test_missing_and_skipped_outcomes_have_distinct_statuses(self):
        passed = ResultRecord("test", "suite", "test", "passed", 0.1)
        missing = aggregate_results([[passed], []])["test"]
        skipped = aggregate_results(
            [
                [passed],
                [ResultRecord("test", "suite", "test", "skipped", 0.1)],
            ]
        )["test"]
        absent = ResultSummary("test", "suite", "test")

        self.assertEqual(missing.observed_runs, 1)
        self.assertEqual(missing.runs_missing(2), 1)
        self.assertEqual(missing.observation_status(2), "intermittently missing")
        self.assertEqual(skipped.observed_runs, 2)
        self.assertEqual(skipped.runs_missing(2), 0)
        self.assertEqual(skipped.observation_status(2), "intermittently skipped")
        self.assertEqual(absent.observation_status(2), "consistently absent")
        self.assertEqual(absent.observation_status(0), "no completed runs")

    def test_minimum_observations_only_gates_mixed_outcomes(self):
        summaries = aggregate_results(
            [[
                ResultRecord("mixed", "suite", "mixed", "passed", 0.1),
                ResultRecord("mixed", "suite", "mixed", "failed", 0.1),
                ResultRecord("stable", "suite", "stable", "passed", 0.1),
                ResultRecord("broken", "suite", "broken", "failed", 0.1),
            ]],
            minimum_observations=3,
        )

        self.assertEqual(summaries["mixed"].classification, "insufficient data")
        self.assertEqual(summaries["stable"].classification, "stable")
        self.assertEqual(summaries["broken"].classification, "broken")
        self.assertEqual(summaries["mixed"].executed, 2)


if __name__ == "__main__":
    unittest.main()
