import sqlite3
import tempfile
import unittest
from pathlib import Path

from flaky_test_detector.core import run_detection


class RunnerTests(unittest.TestCase):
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

    def test_intermittently_missing_and_skipped_tests_are_distinguished(self):
        with tempfile.TemporaryDirectory() as temporary_directory:
            root = Path(temporary_directory)
            suite = root / "test_presence.py"
            suite.write_text(
                "import os\n"
                "import pytest\n"
                "def test_sometimes_missing():\n"
                "    assert True\n"
                "def test_intermittently_skipped():\n"
                "    if os.environ['FLAKY_TEST_SEED'] == '102':\n"
                "        pytest.skip('seed-specific skip')\n"
                "    assert True\n"
                "def test_control():\n"
                "    assert True\n",
                encoding="utf-8",
            )
            (root / "conftest.py").write_text(
                "import os\n"
                "def pytest_collection_modifyitems(session, config, items):\n"
                "    if os.environ.get('FLAKY_TEST_SEED') == '102':\n"
                "        items[:] = [item for item in items "
                "if item.name != 'test_sometimes_missing']\n",
                encoding="utf-8",
            )

            detection = run_detection(
                suite, 2, root / "presence.sqlite3", seed=101
            )

        missing = next(
            item
            for test_id, item in detection.summaries.items()
            if test_id.endswith("::test_sometimes_missing")
        )
        skipped = next(
            item
            for test_id, item in detection.summaries.items()
            if test_id.endswith("::test_intermittently_skipped")
        )
        self.assertEqual(detection.completed_runs, 2)
        self.assertEqual(missing.classification, "stable")
        self.assertEqual(missing.observation_status(2), "intermittently missing")
        self.assertEqual(missing.runs_missing(2), 1)
        self.assertEqual(skipped.observation_status(2), "intermittently skipped")
        self.assertEqual(skipped.runs_missing(2), 0)

    def test_test_absent_from_every_completed_run_is_reported_from_history(self):
        with tempfile.TemporaryDirectory() as temporary_directory:
            root = Path(temporary_directory)
            suite = root / "test_disappears.py"
            suite.write_text(
                "def test_known():\n"
                "    assert True\n"
                "def test_control():\n"
                "    assert True\n",
                encoding="utf-8",
            )
            database = root / "absent.sqlite3"
            run_detection(suite, 1, database, seed=10)
            (root / "conftest.py").write_text(
                "def pytest_collection_modifyitems(session, config, items):\n"
                "    items[:] = [item for item in items "
                "if item.name != 'test_known']\n",
                encoding="utf-8",
            )

            current = run_detection(suite, 2, database, seed=20)

        absent = next(
            item
            for test_id, item in current.summaries.items()
            if test_id.endswith("::test_known")
        )
        self.assertEqual(current.completed_runs, 2)
        self.assertEqual(absent.classification, "not evaluated")
        self.assertEqual(absent.observation_status(2), "consistently absent")
        self.assertEqual(absent.runs_missing(2), 2)

    def test_incomplete_run_does_not_count_as_missing_or_observed(self):
        with tempfile.TemporaryDirectory() as temporary_directory:
            root = Path(temporary_directory)
            suite = root / "test_incomplete.py"
            suite.write_text(
                "def test_known():\n"
                "    assert True\n",
                encoding="utf-8",
            )
            database = root / "incomplete.sqlite3"
            run_detection(suite, 1, database, seed=1)

            def incomplete_pytest(command, **kwargs):
                junit_path = Path(command[command.index("--junitxml") + 1])
                junit_path.write_text(
                    '<testsuites><testsuite><testcase '
                    'classname="test_incomplete" name="test_known" />'
                    "</testsuite></testsuites>",
                    encoding="utf-8",
                )
                return subprocess.CompletedProcess(command, 2, stdout="incomplete")

            with patch(
                "flaky_test_detector.execution.subprocess.run",
                side_effect=incomplete_pytest,
            ):
                current = run_detection(suite, 3, database, seed=2)

        summary = next(
            item
            for test_id, item in current.summaries.items()
            if test_id.endswith("::test_known")
        )
        self.assertEqual(current.completed_runs, 0)
        self.assertEqual(len(current.run_details[0].tests), 1)
        self.assertEqual(summary.classification, "not evaluated")
        self.assertEqual(summary.observation_status(0), "no completed runs")
        self.assertEqual(summary.runs_missing(0), 0)
        self.assertEqual(summary.observed_runs, 0)

    def test_completed_runs_without_any_test_results_are_counted(self):
        with tempfile.TemporaryDirectory() as temporary_directory:
            root = Path(temporary_directory)
            empty_suite = root / "empty"
            empty_suite.mkdir()

            def empty_pytest(command, **kwargs):
                junit_path = Path(command[command.index("--junitxml") + 1])
                junit_path.write_text("<testsuites />", encoding="utf-8")
                return subprocess.CompletedProcess(command, 0, stdout="")

            with patch(
                "flaky_test_detector.execution.subprocess.run",
                side_effect=empty_pytest,
            ):
                detection = run_detection(
                    empty_suite, 2, root / "empty.sqlite3", seed=5
                )

        self.assertEqual(detection.completed_runs, 2)
        self.assertEqual(detection.summaries, {})
        self.assertEqual(detection.runs_without_test_results, 2)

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
