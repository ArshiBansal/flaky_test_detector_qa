import json
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from flaky_test_detector.core import initialize_database, load_detection, run_detection
from flaky_test_detector.report import historical_status, render_report


class RunnerTests(unittest.TestCase):
    def test_rejects_invalid_pytest_environment_metadata(self):
        for metadata in (
            [],
            {"nested": {"value": "invalid"}},
            {"number": 1},
        ):
            with (
                self.subTest(metadata=metadata),
                tempfile.TemporaryDirectory() as temporary_directory,
            ):
                root = Path(temporary_directory)
                suite = root / "test_suite.py"
                suite.write_text("def test_passes():\n    assert True\n", encoding="utf-8")
                database = root / "results.sqlite3"

                def fake_pytest(command, **kwargs):
                    junit_path = Path(command[command.index("--junitxml") + 1])
                    junit_path.write_text("<testsuites/>", encoding="utf-8")
                    metadata_path = Path(kwargs["env"]["FLAKY_TEST_METADATA_FILE"])
                    metadata_path.write_text(
                        json.dumps(metadata), encoding="utf-8"
                    )
                    return subprocess.CompletedProcess(command, 0, stdout="")

                with patch(
                    "flaky_test_detector.execution.subprocess.run",
                    side_effect=fake_pytest,
                ):
                    detection = run_detection(suite, 1, database)

                self.assertIn(
                    "valid pytest environment metadata", detection.execution_error
                )
                self.assertEqual(detection.environment, {})

    def test_rejects_invalid_persisted_environment_metadata(self):
        for index, metadata in enumerate(
            (
                "[]",
                '{"nested": {"value": "invalid"}}',
                '{"number": 1}',
            )
        ):
            with (
                self.subTest(metadata=metadata),
                tempfile.TemporaryDirectory() as temporary_directory,
            ):
                database = Path(temporary_directory) / "results.sqlite3"
                initialize_database(database)
                connection = sqlite3.connect(str(database))
                try:
                    connection.execute(
                        """INSERT INTO sessions
                           (session_id, suite_path, base_seed, requested_runs,
                            minimum_observations, started_at, status, environment_json)
                           VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
                        (
                            "session-{}".format(index),
                            "suite.py",
                            12,
                            1,
                            2,
                            "2024-01-01T00:00:00+00:00",
                            "complete",
                            metadata,
                        ),
                    )
                    connection.commit()
                finally:
                    connection.close()

                with self.assertRaisesRegex(
                    ValueError, "Invalid persisted environment metadata"
                ):
                    load_detection(database, "session-{}".format(index))

    def test_rejects_integer_values_that_sqlite_cannot_store(self):
        with tempfile.TemporaryDirectory() as temporary_directory:
            root = Path(temporary_directory)
            suite = root / "test_suite.py"
            suite.write_text("def test_passes():\n    assert True\n", encoding="utf-8")
            oversized = 2**63

            invalid_options = (
                {"seed": oversized},
                {"runs": oversized},
                {"minimum_observations": oversized},
            )
            for index, options in enumerate(invalid_options):
                with self.subTest(options=options):
                    with self.assertRaisesRegex(ValueError, "signed 64-bit"):
                        run_detection(
                            suite,
                            options.get("runs", 1),
                            root / "rejected-{}.sqlite3".format(index),
                            seed=options.get("seed"),
                            minimum_observations=options.get(
                                "minimum_observations", 2
                            ),
                        )

            self.assertFalse(any(root.glob("rejected-*.sqlite3")))

    def test_rejects_seed_sequences_that_overflow_sqlite_integer_storage(self):
        with tempfile.TemporaryDirectory() as temporary_directory:
            root = Path(temporary_directory)
            suite = root / "test_suite.py"
            suite.write_text("def test_passes():\n    assert True\n", encoding="utf-8")
            database = root / "overflow.sqlite3"

            with self.assertRaisesRegex(ValueError, "Final run seed.*signed 64-bit"):
                run_detection(suite, 2, database, seed=2**63 - 1)

            self.assertFalse(database.exists())

    def test_rejects_non_finite_timeouts_before_creating_database(self):
        with tempfile.TemporaryDirectory() as temporary_directory:
            root = Path(temporary_directory)
            suite = root / "test_suite.py"
            suite.write_text("def test_passes():\n    assert True\n", encoding="utf-8")

            for timeout in (
                float("nan"),
                float("inf"),
                float("-inf"),
                10**1000,
            ):
                with self.subTest(timeout=timeout):
                    with self.assertRaisesRegex(ValueError, "finite number"):
                        run_detection(
                            suite, 1, root / "timeout.sqlite3", timeout=timeout
                        )

            self.assertFalse((root / "timeout.sqlite3").exists())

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
                connection.execute(
                    """CREATE TABLE test_results (
                       run_id INTEGER NOT NULL, test_id TEXT NOT NULL,
                       classname TEXT NOT NULL, test_name TEXT NOT NULL,
                       outcome TEXT NOT NULL, duration REAL NOT NULL,
                       message TEXT NOT NULL, PRIMARY KEY (run_id, test_id))"""
                )
                connection.commit()
            finally:
                connection.close()

            initialize_database(database)
            connection = sqlite3.connect(str(database))
            try:
                session_columns = {
                    row[1] for row in connection.execute("PRAGMA table_info(sessions)")
                }
                default_value = next(
                    row[4]
                    for row in connection.execute("PRAGMA table_info(sessions)")
                    if row[1] == "minimum_observations"
                )
                run_columns = {
                    row[1] for row in connection.execute("PRAGMA table_info(runs)")
                }
                result_columns = {
                    row[1]
                    for row in connection.execute("PRAGMA table_info(test_results)")
                }
            finally:
                connection.close()

        self.assertIn("minimum_observations", session_columns)
        self.assertEqual(default_value, "2")
        self.assertIn("environment_json", session_columns)
        self.assertIn("output", run_columns)
        self.assertIn("node_id", result_columns)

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

    def test_forwards_pytest_options_and_records_replay_context(self):
        with tempfile.TemporaryDirectory() as temporary_directory:
            root = Path(temporary_directory)
            suite = root / "test_suite.py"
            suite.write_text("def test_passes():\n    assert True\n", encoding="utf-8")
            command = []

            def fake_pytest(arguments, **kwargs):
                command.extend(arguments)
                junit_path = Path(arguments[arguments.index("--junitxml") + 1])
                junit_path.write_text("<testsuites/>", encoding="utf-8")
                return subprocess.CompletedProcess(arguments, 0, stdout="")

            pytest_args = ["-m", "slow", "-k", "database", "--maxfail=1"]
            with patch(
                "flaky_test_detector.execution.subprocess.run",
                side_effect=fake_pytest,
            ) as run_process:
                detection = run_detection(
                    suite,
                    1,
                    root / "results.sqlite3",
                    seed=10,
                    working_directory=root,
                    pytest_args=pytest_args,
                )

        self.assertEqual(command[-len(pytest_args):], pytest_args)
        self.assertEqual(run_process.call_args.kwargs["cwd"], str(root))
        self.assertEqual(detection.environment["working_directory"], str(root))
        self.assertEqual(detection.environment["python_executable"], sys.executable)
        self.assertEqual(
            json.loads(detection.environment["pytest_args_json"]), pytest_args
        )

    def test_reuses_dependency_manifest_across_repeated_pytest_processes(self):
        with tempfile.TemporaryDirectory() as temporary_directory:
            root = Path(temporary_directory)
            suite = root / "test_suite.py"
            suite.write_text("def test_passes():\n    assert True\n", encoding="utf-8")
            manifests = []
            cached_manifest = '["pytest==9.1.1"]'

            def fake_pytest(command, **kwargs):
                environment = kwargs["env"]
                manifests.append(
                    environment.get("FLAKY_TEST_DEPENDENCY_MANIFEST")
                )
                Path(environment["FLAKY_TEST_METADATA_FILE"]).write_text(
                    json.dumps(
                        {
                            "dependency_manifest_json": cached_manifest,
                            "dependency_fingerprint": "fingerprint",
                        }
                    ),
                    encoding="utf-8",
                )
                junit_path = Path(command[command.index("--junitxml") + 1])
                junit_path.write_text("<testsuites/>", encoding="utf-8")
                return subprocess.CompletedProcess(command, 0, stdout="")

            with patch(
                "flaky_test_detector.execution.subprocess.run",
                side_effect=fake_pytest,
            ):
                run_detection(suite, 2, root / "results.sqlite3", seed=3)

        self.assertEqual(manifests, [None, cached_manifest])

    def test_invalid_working_directory_does_not_create_a_session_database(self):
        with tempfile.TemporaryDirectory() as temporary_directory:
            root = Path(temporary_directory)
            suite = root / "test_suite.py"
            suite.write_text("def test_passes():\n    assert True\n", encoding="utf-8")
            database = root / "results.sqlite3"

            with self.assertRaisesRegex(ValueError, "working directory is not a directory"):
                run_detection(
                    suite,
                    1,
                    database,
                    working_directory=root / "missing",
                )

            self.assertFalse(database.exists())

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
            self.assertIn("1 passed", detection.run_details[0].output)
            self.assertIn("pytest_version", detection.environment)

    def test_invalid_utf8_output_does_not_leave_detection_running(self):
        with tempfile.TemporaryDirectory() as temporary_directory:
            root = Path(temporary_directory)
            suite = root / "test_invalid_output.py"
            suite.write_text(
                "import os\n"
                "def test_emits_invalid_utf8():\n"
                "    os.write(1, b'\\xff')\n"
                "    assert True\n",
                encoding="utf-8",
            )
            (root / "pytest.ini").write_text(
                "[pytest]\naddopts = -s\n", encoding="utf-8"
            )
            database = root / "invalid-output.sqlite3"

            with patch(
                "flaky_test_detector.execution.subprocess.run",
                wraps=subprocess.run,
            ) as run_process:
                detection = run_detection(suite, 1, database, seed=41, timeout=30)

            self.assertEqual(run_process.call_args.kwargs["encoding"], "utf-8")
            self.assertEqual(run_process.call_args.kwargs["errors"], "replace")
            self.assertIsNone(detection.execution_error)
            self.assertEqual(detection.completed_runs, 1)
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
            replay_seed = 2**40 + 73
            suite.write_text(
                "import os\n"
                "def test_selected():\n"
                f"    assert os.environ['FLAKY_TEST_SEED'] == '{replay_seed}'\n"
                "def test_not_selected():\n"
                "    assert False\n",
                encoding="utf-8",
            )
            database = root / "replay.sqlite3"

            detection = run_detection(
                Path("{}::test_selected".format(suite)),
                1,
                database,
                seed=replay_seed,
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

            self.assertEqual(stored_seed, replay_seed)
            self.assertEqual(stored_results, 1)

    def test_persists_exact_parameterized_node_id_for_replay(self):
        with tempfile.TemporaryDirectory() as temporary_directory:
            root = Path(temporary_directory)
            suite = root / "test_parameterized.py"
            suite.write_text(
                "import pytest\n"
                "@pytest.mark.parametrize('value', ['pass-case', 'fail case'])\n"
                "def test_parameter(value):\n"
                "    assert value != 'fail case'\n",
                encoding="utf-8",
            )
            database = root / "parameterized.sqlite3"

            detection = run_detection(suite, 1, database, seed=19)
            reloaded = load_detection(database, detection.session_id)
            failure = next(
                result
                for result in reloaded.run_details[0].tests
                if result.outcome == "failed"
            )
            replay = run_detection(
                Path(failure.node_id), 1, root / "replay.sqlite3", seed=19
            )
            report = render_report(reloaded)

        expected_node_id = str(suite.resolve()) + "::test_parameter[fail case]"
        self.assertEqual(failure.node_id, expected_node_id)
        self.assertEqual(len(replay.run_details[0].tests), 1)
        self.assertEqual(replay.run_details[0].tests[0].node_id, expected_node_id)
        self.assertIn(expected_node_id, report)
        self.assertIn("No prior session for comparison", report)

    def test_absolute_suite_uses_its_project_working_directory(self):
        with tempfile.TemporaryDirectory() as temporary_directory:
            root = Path(temporary_directory)
            suite = root / "test_relative_data.py"
            (root / "expected.txt").write_text("project data", encoding="utf-8")
            suite.write_text(
                "from pathlib import Path\n"
                "def test_reads_project_relative_data():\n"
                "    assert Path('expected.txt').read_text() == 'project data'\n",
                encoding="utf-8",
            )

            detection = run_detection(
                suite, 1, root / "results.sqlite3", seed=1
            )

        self.assertIsNone(detection.execution_error)
        self.assertEqual(detection.completed_runs, 1)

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
        self.assertIn("dependency_fingerprint", current.history[-1].environment)
        self.assertIn(
            "dependency_manifest_json", current.history[-1].environment
        )

    def test_classification_history_tracks_multiple_prior_sessions(self):
        with tempfile.TemporaryDirectory() as temporary_directory:
            root = Path(temporary_directory)
            suite = root / "test_history_timeline.py"
            database = root / "history.sqlite3"

            suite.write_text(
                "def test_history():\n"
                "    assert True\n",
                encoding="utf-8",
            )
            first = run_detection(suite, 1, database, seed=1)

            suite.write_text(
                "import os\n"
                "def test_history():\n"
                "    assert os.environ['FLAKY_TEST_SEED'] == '2'\n",
                encoding="utf-8",
            )
            second = run_detection(suite, 2, database, seed=2)

            suite.write_text(
                "def test_history():\n"
                "    assert False\n",
                encoding="utf-8",
            )
            third = run_detection(suite, 1, database, seed=4)
            report = render_report(third)

        summary = next(iter(third.summaries.values()))
        self.assertEqual(summary.classification, "broken")
        self.assertEqual(third.comparison_session_id, second.session_id)
        self.assertEqual(
            [history.summaries[summary.test_id].classification for history in third.history],
            ["stable", "flaky"],
        )
        self.assertIn(first.session_id[:8], report)
        self.assertIn("Classification history", report)
        self.assertIn("Stable", report)
        self.assertIn("Flaky", report)
        self.assertIn("Broken", report)

    def test_timeout_persists_partial_pytest_output(self):
        with tempfile.TemporaryDirectory() as temporary_directory:
            root = Path(temporary_directory)
            suite = root / "test_timeout.py"
            suite.write_text("def test_slow():\n    pass\n", encoding="utf-8")
            partial_output = b"collected 1 item\nrunning slow test"

            with patch(
                "flaky_test_detector.execution.subprocess.run",
                side_effect=subprocess.TimeoutExpired(
                    ["python", "-m", "pytest"], 0.1, output=partial_output
                ),
            ):
                detection = run_detection(
                    suite, 1, root / "timeout.sqlite3", seed=5, timeout=0.1
                )

            stored = detection.run_details[0].output
            report = render_report(detection)

        self.assertIn("exceeded", detection.execution_error)
        self.assertEqual(stored, partial_output.decode("utf-8"))
        self.assertIn("collected 1 item", report)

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

    def test_incomplete_run_does_not_count_partial_results_or_absences(self):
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
        self.assertEqual(current.runs_without_test_results, 0)

    def test_completed_runs_without_test_results_are_counted(self):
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
