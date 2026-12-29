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
        self.assertEqual(results[1].message, "assertion failed")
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
