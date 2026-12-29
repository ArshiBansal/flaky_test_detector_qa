import argparse
import json
import os
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
from pathlib import Path
from unittest.mock import patch

from flaky_test_detector.cli import _positive_float, main
from flaky_test_detector.core import DetectionRun, TestSummary as ResultSummary


class PositiveFloatTests(unittest.TestCase):
    def test_accepts_positive_finite_values(self):
        self.assertEqual(_positive_float("0.5"), 0.5)

    def test_rejects_non_finite_and_non_positive_values(self):
        for value in ("nan", "inf", "-inf", "0", "-1"):
            with self.subTest(value=value):
                with self.assertRaises(argparse.ArgumentTypeError):
                    _positive_float(value)


class CliErrorHandlingTests(unittest.TestCase):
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

    def test_findings_remain_informational_unless_a_gate_is_requested(self):
        flaky = ResultSummary("suite::test_flaky", "suite", "test_flaky", passed=1, failed=1)
        detection = DetectionRun("session", 1, 2, 2, {flaky.test_id: flaky})
        with patch("flaky_test_detector.cli.run_detection", return_value=detection), patch(
            "flaky_test_detector.cli.write_report", return_value=Path("report.html")
        ), redirect_stdout(StringIO()):
            self.assertEqual(main(["run", "tests"]), 0)
            self.assertEqual(main(["run", "tests", "--fail-on", "flaky"]), 1)

    def test_text_output_shows_missing_run_status(self):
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
            self.assertEqual(payload["runs_without_test_results"], 0)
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
            self.assertTrue(report.exists())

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
