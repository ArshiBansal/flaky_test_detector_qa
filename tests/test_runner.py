import subprocess
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from flaky_test_detector.core import run_detection


class RunnerTests(unittest.TestCase):
    def test_uses_selected_python_executable_and_defaults_to_current_interpreter(self):
        with tempfile.TemporaryDirectory() as temporary_directory:
            root = Path(temporary_directory)
            suite = root / "test_suite.py"
            suite.write_text("def test_passes():\n    assert True\n", encoding="utf-8")
            commands = []

            def fake_pytest(command, **kwargs):
                commands.append(command)
                junit_path = Path(command[command.index("--junitxml") + 1])
                junit_path.write_text("<testsuites/>", encoding="utf-8")
                return subprocess.CompletedProcess(command, 0, stdout="")

            with patch("flaky_test_detector.core.subprocess.run", side_effect=fake_pytest):
                run_detection(suite, 1, root / "default.sqlite3")
                run_detection(
                    suite,
                    1,
                    root / "selected.sqlite3",
                    python_executable="project-python",
                )

        self.assertEqual(commands[0][0], sys.executable)
        self.assertEqual(commands[1][0], "project-python")

    def test_runs_pytest_and_persists_each_observation(self):
        with tempfile.TemporaryDirectory() as temporary_directory:
            root = Path(temporary_directory)
            suite = root / "test_suite.py"
            suite.write_text("def test_passes():\n    assert True\n", encoding="utf-8")
            database = root / "results.sqlite3"

            detection = run_detection(suite, 1, database, seed=41, timeout=30)

            self.assertIsNone(detection.execution_error)
            self.assertEqual(detection.completed_runs, 1)
            summary = next(
                item
                for test_id, item in detection.summaries.items()
                if test_id.endswith("::test_passes")
            )
            self.assertEqual(summary.classification, "stable")
            connection = sqlite3.connect(str(database))
            try:
                session_status = connection.execute(
                    "SELECT status FROM sessions WHERE session_id = ?",
                    (detection.session_id,),
                ).fetchone()[0]
                result_count = connection.execute(
                    """SELECT COUNT(*) FROM test_results
                       JOIN runs USING (run_id) WHERE session_id = ?""",
                    (detection.session_id,),
                ).fetchone()[0]
            finally:
                connection.close()
            self.assertEqual(session_status, "complete")
            self.assertEqual(result_count, 1)

    def test_no_tests_is_reported_as_an_execution_error(self):
        with tempfile.TemporaryDirectory() as temporary_directory:
            root = Path(temporary_directory)
            empty_suite = root / "empty"
            empty_suite.mkdir()

            detection = run_detection(
                empty_suite, 1, root / "results.sqlite3", seed=1, timeout=30
            )

            self.assertEqual(detection.completed_runs, 0)
            self.assertIn("could not complete", detection.execution_error.lower())


if __name__ == "__main__":
    unittest.main()
