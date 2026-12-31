import argparse
import json
import os
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from contextlib import closing, redirect_stderr, redirect_stdout
from io import StringIO
from pathlib import Path
from unittest.mock import patch

from flaky_test_detector.cli import (
    _detection_json,
    _positive_float,
    build_parser,
    main,
)
from flaky_test_detector.core import (
    DetectionRun,
    RunDetail,
    TestResult as ResultRecord,
    TestSummary as ResultSummary,
    initialize_database,
)


class PositiveFloatTests(unittest.TestCase):
    def test_accepts_positive_finite_values(self):
        self.assertEqual(_positive_float("0.5"), 0.5)

    def test_rejects_non_finite_and_non_positive_values(self):
        for value in ("nan", "inf", "-inf", "0", "-1"):
            with self.subTest(value=value):
                with self.assertRaises(argparse.ArgumentTypeError):
                    _positive_float(value)


class PythonArgumentTests(unittest.TestCase):
    def test_defaults_to_the_current_interpreter(self):
        arguments = build_parser().parse_args(["run", "tests"])

        self.assertEqual(arguments.python, sys.executable)


class CliErrorHandlingTests(unittest.TestCase):
    def test_run_rejects_report_database_path_collision(self):
        stderr = StringIO()
        with tempfile.TemporaryDirectory() as temporary_directory:
            database = Path(temporary_directory) / "results.sqlite3"
            with redirect_stderr(stderr):
                result = main(
                    [
                        "run",
                        "tests",
                        "--db",
                        str(database),
                        "--report",
                        str(database),
                    ]
                )

        self.assertEqual(result, 2)
        self.assertIn("HTML report path must be different", stderr.getvalue())

    def test_report_rejects_report_database_path_collision(self):
        stderr = StringIO()
        with tempfile.TemporaryDirectory() as temporary_directory:
            database = Path(temporary_directory) / "results.sqlite3"
            with redirect_stderr(stderr):
                result = main(
                    [
                        "report",
                        "--db",
                        str(database),
                        "--output",
                        str(database),
                    ]
                )

        self.assertEqual(result, 2)
        self.assertIn("HTML report path must be different", stderr.getvalue())

    def test_oversized_seed_is_reported_without_traceback(self):
        stderr = StringIO()
        with tempfile.TemporaryDirectory() as temporary_directory:
            database = Path(temporary_directory) / "results.sqlite3"
            with redirect_stderr(stderr):
                result = main(
                    [
                        "run",
                        "sample_tests",
                        "--seed",
                        str(2**63),
                        "--db",
                        str(database),
                    ]
                )

            self.assertFalse(database.exists())

        self.assertEqual(result, 2)
        self.assertIn("flaky: Seed must fit in a signed 64-bit integer", stderr.getvalue())
        self.assertNotIn("Traceback", stderr.getvalue())

    def test_sqlite_errors_use_flaky_error_response(self):
        stderr = StringIO()
        with patch(
            "flaky_test_detector.cli.run_detection",
            side_effect=sqlite3.OperationalError("database is locked"),
        ):
            with redirect_stderr(stderr):
                result = main(["run", "tests"])

        self.assertEqual(result, 2)
        self.assertEqual(stderr.getvalue(), "flaky: database is locked\n")

    def test_history_reports_no_sessions_for_missing_or_empty_database(self):
        with tempfile.TemporaryDirectory() as temporary_directory:
            root = Path(temporary_directory)
            missing_database = root / "missing.sqlite3"
            empty_database = root / "empty.sqlite3"
            empty_database.touch()

            for database in (missing_database, empty_database):
                with self.subTest(database=database.name):
                    stdout = StringIO()
                    stderr = StringIO()
                    with redirect_stdout(stdout), redirect_stderr(stderr):
                        result = main(["history", "--db", str(database)])

                    self.assertEqual(result, 0)
                    self.assertEqual(stdout.getvalue(), "No detection sessions found.\n")
                    self.assertEqual(stderr.getvalue(), "")
            self.assertFalse(missing_database.exists())

    def test_report_marks_interrupted_session_without_run_as_incomplete(self):
        with tempfile.TemporaryDirectory() as temporary_directory:
            root = Path(temporary_directory)
            database = root / "running.sqlite3"
            session_id = "interrupted-session"
            initialize_database(database)
            with closing(sqlite3.connect(str(database))) as connection:
                connection.execute(
                    """INSERT INTO sessions
                       (session_id, suite_path, base_seed, requested_runs,
                        minimum_observations, started_at, status)
                       VALUES (?, ?, ?, ?, ?, ?, 'running')""",
                    (
                        session_id,
                        "tests/",
                        17,
                        3,
                        2,
                        "2026-12-29T00:00:00+00:00",
                    ),
                )
                connection.commit()
            report_path = root / "interrupted.html"
            stdout = StringIO()
            stderr = StringIO()

            with redirect_stdout(stdout), redirect_stderr(stderr):
                result = main(
                    [
                        "report",
                        session_id,
                        "--db",
                        str(database),
                        "--output",
                        str(report_path),
                    ]
                )

            report = report_path.read_text(encoding="utf-8")

        self.assertEqual(result, 0, stderr.getvalue())
        self.assertEqual(stderr.getvalue(), "")
        self.assertIn("Status: Incomplete", report)
        self.assertIn("persisted session status: running", report)

    def test_findings_remain_informational_unless_a_gate_is_requested(self):
        flaky = ResultSummary("suite::test_flaky", "suite", "test_flaky", passed=1, failed=1)
        detection = DetectionRun("session", 1, 2, 2, {flaky.test_id: flaky})
        with patch("flaky_test_detector.cli.run_detection", return_value=detection), patch(
            "flaky_test_detector.cli.write_report", return_value=Path("report.html")
        ), redirect_stdout(StringIO()):
            self.assertEqual(main(["run", "tests"]), 0)
            self.assertEqual(main(["run", "tests", "--fail-on", "flaky"]), 1)

    def test_run_forwards_the_selected_python_executable(self):
        detection = DetectionRun("session", 1, 1, 1)
        with patch(
            "flaky_test_detector.cli.run_detection", return_value=detection
        ) as run_detection, patch(
            "flaky_test_detector.cli.write_report", return_value=Path("report.html")
        ), redirect_stdout(StringIO()):
            result = main(["run", "tests", "--python", "project-python"])

        self.assertEqual(result, 0)
        self.assertEqual(
            run_detection.call_args.kwargs["python_executable"], "project-python"
        )

    def test_run_forwards_minimum_observations(self):
        detection = DetectionRun("session", 1, 1, 1)
        with patch(
            "flaky_test_detector.cli.run_detection", return_value=detection
        ) as run_detection, patch(
            "flaky_test_detector.cli.write_report", return_value=Path("report.html")
        ), redirect_stdout(StringIO()):
            result = main(
                ["run", "tests", "--min-observations", "4"]
            )

        self.assertEqual(result, 0)
        self.assertEqual(run_detection.call_args.kwargs["minimum_observations"], 4)

    def test_run_forwards_pytest_options_after_the_separator(self):
        detection = DetectionRun("session", 1, 1, 1)
        pytest_args = ["-m", "slow", "-k", "database", "--maxfail=1"]
        with patch(
            "flaky_test_detector.cli.run_detection", return_value=detection
        ) as run_detection, patch(
            "flaky_test_detector.cli.write_report", return_value=Path("report.html")
        ), redirect_stdout(StringIO()):
            result = main(
                ["run", "tests", "--runs", "2", "--", *pytest_args]
            )

        self.assertEqual(result, 0)
        self.assertEqual(run_detection.call_args.kwargs["pytest_args"], pytest_args)

    def test_run_forwards_an_explicit_pytest_working_directory(self):
        detection = DetectionRun("session", 1, 1, 1)
        with patch(
            "flaky_test_detector.cli.run_detection", return_value=detection
        ) as run_detection, patch(
            "flaky_test_detector.cli.write_report", return_value=Path("report.html")
        ), redirect_stdout(StringIO()):
            result = main(["run", "tests", "--cwd", "project-root"])

        self.assertEqual(result, 0)
        self.assertEqual(
            run_detection.call_args.kwargs["working_directory"], Path("project-root")
        )

    def test_text_output_reports_observation_status_and_missing_count(self):
        summary = ResultSummary("suite::test", "suite", "test", passed=1)
        detection = DetectionRun("session", 1, 2, 2, {summary.test_id: summary})
        stdout = StringIO()
        with patch(
            "flaky_test_detector.cli.run_detection", return_value=detection
        ), patch(
            "flaky_test_detector.cli.write_report", return_value=Path("report.html")
        ), redirect_stdout(stdout):
            self.assertEqual(main(["run", "tests"]), 0)

        self.assertIn("intermittently missing", stdout.getvalue())
        self.assertIn("missing 1/2 completed runs", stdout.getvalue())

    def test_json_reports_missing_observations(self):
        summary = ResultSummary("suite::test", "suite", "test", passed=1)
        detection = DetectionRun("session", 1, 2, 2, {summary.test_id: summary})

        payload = _detection_json(detection, Path("report.html"))

        self.assertEqual(payload["tests"][0]["runs_missing"], 1)
        self.assertEqual(
            payload["tests"][0]["observation_status"], "intermittently missing"
        )
        self.assertEqual(payload["runs_without_test_results"], 0)

    def test_json_marks_partial_observations_from_incomplete_runs(self):
        result = ResultRecord("suite::test", "suite", "test", "passed", 0.1)
        summary = ResultSummary("suite::test", "suite", "test")
        detection = DetectionRun(
            "session",
            1,
            2,
            0,
            {summary.test_id: summary},
            execution_error="pytest timed out",
            run_details=[
                RunDetail(
                    1,
                    1,
                    None,
                    [result],
                    execution_error="pytest timed out",
                    output="partial output",
                )
            ],
        )

        payload = _detection_json(detection, Path("report.html"))

        self.assertEqual(payload["tests"][0]["observed"], 0)
        self.assertEqual(payload["tests"][0]["observations"][0]["outcome"], "passed")
        self.assertFalse(payload["tests"][0]["observations"][0]["completed"])
        self.assertEqual(payload["runs"][0]["output"], "partial output")


class CliIntegrationTests(unittest.TestCase):
    def test_module_cli_persists_json_history_and_recreated_report(self):
        project_root = Path(__file__).resolve().parents[1]
        with tempfile.TemporaryDirectory() as temporary_directory:
            root = Path(temporary_directory)
            suite = root / "test_seed_sensitive.py"
            suite.write_text(
                "import os\n"
                "def test_seed_sensitive():\n"
                "    assert os.environ['FLAKY_TEST_SEED'] != '7'\n",
                encoding="utf-8",
            )
            database = root / "results.sqlite3"
            report = root / "run.html"
            environment = os.environ.copy()
            command = [
                sys.executable,
                "-m",
                "flaky_test_detector",
                "run",
                str(suite),
                "--runs",
                "2",
                "--seed",
                "7",
                "--db",
                str(database),
                "--report",
                str(report),
                "--json",
                "--fail-on",
                "flaky",
            ]
            result = subprocess.run(
                command,
                cwd=str(project_root),
                env=environment,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                check=False,
            )

            self.assertEqual(result.returncode, 1, result.stderr)
            payload = json.loads(result.stdout)
            self.assertEqual([run["seed"] for run in payload["runs"]], [7, 8])
            self.assertEqual(payload["tests"][0]["classification"], "flaky")
            self.assertEqual(payload["tests"][0]["observed"], 2)
            self.assertEqual(payload["tests"][0]["historical_status"], "No prior session")
            self.assertEqual(payload["minimum_observations"], 2)
            self.assertEqual(
                [item["outcome"] for item in payload["tests"][0]["observations"]],
                ["failed", "passed"],
            )
            self.assertEqual(payload["tests"][0]["observed_runs"], 2)
            self.assertEqual(payload["tests"][0]["runs_missing"], 0)
            self.assertEqual(
                payload["tests"][0]["observation_status"],
                "present in every completed run",
            )
            self.assertEqual(
                payload["tests"][0]["classification_history"][0]["classification"],
                "flaky",
            )
            self.assertIn("pytest_version", payload["environment"])
            self.assertIn("AssertionError", payload["runs"][0]["output"])
            self.assertTrue(report.exists())
            report_html = report.read_text(encoding="utf-8")
            self.assertIn("Run 1 · seed 7", report_html)
            self.assertIn("flaky run", report_html)
            self.assertIn("--seed 7", report_html)
            self.assertIn("--python", report_html)
            self.assertIn("--cwd", report_html)
            self.assertIn("AssertionError", report_html)

            history = subprocess.run(
                [
                    sys.executable,
                    "-m",
                    "flaky_test_detector",
                    "history",
                    "--db",
                    str(database),
                ],
                cwd=str(project_root),
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                check=False,
            )
            self.assertEqual(history.returncode, 0, history.stderr)
            self.assertIn(payload["session_id"], history.stdout)

            recreated_report = root / "recreated.html"
            recreate = subprocess.run(
                [
                    sys.executable,
                    "-m",
                    "flaky_test_detector",
                    "report",
                    payload["session_id"],
                    "--db",
                    str(database),
                    "--output",
                    str(recreated_report),
                ],
                cwd=str(project_root),
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                check=False,
            )
            self.assertEqual(recreate.returncode, 0, recreate.stderr)
            self.assertIn("Seed", recreated_report.read_text(encoding="utf-8"))

            threshold_report = root / "threshold.html"
            threshold_run = subprocess.run(
                [
                    sys.executable,
                    "-m",
                    "flaky_test_detector",
                    "run",
                    str(suite),
                    "--runs",
                    "2",
                    "--seed",
                    "7",
                    "--min-observations",
                    "3",
                    "--db",
                    str(database),
                    "--report",
                    str(threshold_report),
                    "--json",
                ],
                cwd=str(project_root),
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                check=False,
            )
            self.assertEqual(threshold_run.returncode, 0, threshold_run.stderr)
            threshold_payload = json.loads(threshold_run.stdout)
            self.assertEqual(threshold_payload["minimum_observations"], 3)
            self.assertEqual(
                threshold_payload["comparison_session_id"], payload["session_id"]
            )
            self.assertEqual(
                threshold_payload["tests"][0]["classification"], "insufficient data"
            )
            self.assertEqual(
                threshold_payload["tests"][0]["historical_status"],
                "Insufficient data",
            )
            self.assertIn(
                "Insufficient Data", threshold_report.read_text(encoding="utf-8")
            )

    def test_pytest_selection_options_are_forwarded_to_each_run(self):
        project_root = Path(__file__).resolve().parents[1]
        with tempfile.TemporaryDirectory() as temporary_directory:
            root = Path(temporary_directory)
            suite = root / "test_selection.py"
            suite.write_text(
                "import pytest\n"
                "@pytest.mark.slow\n"
                "def test_selected():\n"
                "    assert True\n"
                "def test_unmarked():\n"
                "    assert True\n",
                encoding="utf-8",
            )
            result = subprocess.run(
                [
                    sys.executable,
                    "-m",
                    "flaky_test_detector",
                    "run",
                    str(suite),
                    "--runs",
                    "1",
                    "--seed",
                    "21",
                    "--db",
                    str(root / "results.sqlite3"),
                    "--report",
                    str(root / "report.html"),
                    "--json",
                    "--",
                    "-m",
                    "slow",
                    "-k",
                    "selected",
                    "--maxfail=1",
                ],
                cwd=str(project_root),
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                check=False,
            )

        self.assertEqual(result.returncode, 0, result.stderr)
        payload = json.loads(result.stdout)
        self.assertEqual(
            [test["test_id"].rsplit("::", 1)[-1] for test in payload["runs"][0]["tests"]],
            ["test_selected"],
        )

    def test_version_option(self):
        project_root = Path(__file__).resolve().parents[1]
        result = subprocess.run(
            [sys.executable, "-m", "flaky_test_detector", "--version"],
            cwd=str(project_root),
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            check=False,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertTrue(result.stdout.startswith("flaky "))


if __name__ == "__main__":
    unittest.main()
