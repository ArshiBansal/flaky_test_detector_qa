import subprocess
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from flaky_test_detector.core import initialize_database, run_detection
from flaky_test_detector.report import historical_status


class RunnerTests(unittest.TestCase):
    def test_existing_database_is_migrated_with_default_threshold(self):
        with tempfile.TemporaryDirectory() as temporary_directory:
            database = Path(temporary_directory) / "legacy.sqlite3"
            connection = sqlite3.connect(str(database))
            try:
                connection.execute(
                    """CREATE TABLE sessions (
                       session_id TEXT PRIMARY KEY, suite_path TEXT NOT NULL,
                       base_seed INTEGER NOT NULL, requested_runs INTEGER NOT NULL,
                       started_at TEXT NOT NULL, completed_at TEXT,
                       status TEXT NOT NULL)"""
                )
                connection.commit()
            finally:
                connection.close()

            initialize_database(database)
            connection = sqlite3.connect(str(database))
            try:
                columns = {
                    row[1] for row in connection.execute("PRAGMA table_info(sessions)")
                }
                default_value = next(
                    row[4]
                    for row in connection.execute("PRAGMA table_info(sessions)")
                    if row[1] == "minimum_observations"
                )
            finally:
                connection.close()

        self.assertIn("minimum_observations", columns)
        self.assertEqual(default_value, "2")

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

            with patch(
                "flaky_test_detector.execution.subprocess.run",
                side_effect=fake_pytest,
            ):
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

    def test_node_id_replay_runs_only_the_selected_test_and_persists_its_seed(self):
        with tempfile.TemporaryDirectory() as temporary_directory:
            root = Path(temporary_directory)
            suite = root / "test_replay.py"
            suite.write_text(
                "import os\n"
                "def test_selected():\n"
                "    assert os.environ['FLAKY_TEST_SEED'] == '73'\n"
                "def test_not_selected():\n"
                "    assert False\n",
                encoding="utf-8",
            )
            database = root / "replay.sqlite3"

            detection = run_detection(
                Path("{}::test_selected".format(suite)),
                1,
                database,
                seed=73,
            )

            self.assertIsNone(detection.execution_error)
            self.assertEqual(detection.completed_runs, 1)
            self.assertEqual(len(detection.run_details[0].tests), 1)
            self.assertTrue(
                detection.run_details[0].tests[0].test_id.endswith("::test_selected")
            )
            self.assertTrue(detection.suite_path.endswith("::test_selected"))
            connection = sqlite3.connect(str(database))
            try:
                stored_seed = connection.execute(
                    """SELECT seed FROM runs
                       JOIN sessions USING (session_id)
                       WHERE sessions.session_id = ?""",
                    (detection.session_id,),
                ).fetchone()[0]
                stored_results = connection.execute(
                    """SELECT COUNT(*) FROM test_results
                       JOIN runs USING (run_id) WHERE session_id = ?""",
                    (detection.session_id,),
                ).fetchone()[0]
            finally:
                connection.close()

            self.assertEqual(stored_seed, 73)
            self.assertEqual(stored_results, 1)

    def test_detection_compares_with_the_latest_earlier_completed_session(self):
        with tempfile.TemporaryDirectory() as temporary_directory:
            root = Path(temporary_directory)
            suite = root / "test_history.py"
            suite.write_text(
                "import os\n"
                "def test_history():\n"
                "    assert os.environ['FLAKY_TEST_SEED'] != '1'\n",
                encoding="utf-8",
            )
            database = root / "history.sqlite3"
            previous = run_detection(suite, 1, database, seed=1)

            suite.write_text(
                "import os\n"
                "def test_history():\n"
                "    assert os.environ['FLAKY_TEST_SEED'] == '3'\n",
                encoding="utf-8",
            )
            current = run_detection(suite, 2, database, seed=2)
            summary = next(iter(current.summaries.values()))

        self.assertEqual(current.comparison_session_id, previous.session_id)
        self.assertEqual(current.minimum_observations, 2)
        self.assertEqual(historical_status(current, summary), "Newly flaky")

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
