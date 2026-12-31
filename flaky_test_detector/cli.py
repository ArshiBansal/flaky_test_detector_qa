"""Command-line interface for flaky test detection."""

import argparse
import json
import math
import sqlite3
import sys
from contextlib import closing
from pathlib import Path
from typing import Optional, Sequence

from . import __version__
from .core import DetectionRun, load_detection, run_detection
from .report import historical_status, summaries_by_classification, write_report


def _positive_int(value: str) -> int:
    try:
        parsed = int(value)
    except ValueError as error:
        raise argparse.ArgumentTypeError("must be an integer") from error
    if parsed < 1:
        raise argparse.ArgumentTypeError("must be at least 1")
    return parsed


def _positive_float(value: str) -> float:
    try:
        parsed = float(value)
    except ValueError as error:
        raise argparse.ArgumentTypeError("must be a number") from error
    if not math.isfinite(parsed) or parsed <= 0:
        raise argparse.ArgumentTypeError("must be a finite number greater than 0")
    return parsed


def _database_argument(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "--db",
        type=Path,
        default=Path(".flaky") / "results.sqlite3",
        help="SQLite results database (default: .flaky/results.sqlite3)",
    )


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="flaky",
        description="Detect flaky pytest tests through repeatable, seeded runs.",
        epilog="Run 'flaky COMMAND --help' for command-specific options.",
    )
    parser.add_argument(
        "--version", action="version", version="%(prog)s {}".format(__version__)
    )
    commands = parser.add_subparsers(dest="command", required=True)

    run_parser = commands.add_parser(
        "run", help="run repeated-test detection and save a report"
    )
    run_parser.add_argument(
        "suite",
        type=Path,
        help="pytest test file, directory, or node ID (FILE::TEST)",
    )
    run_parser.add_argument(
        "--python",
        default=sys.executable,
        metavar="PATH",
        help="Python executable used to run pytest (default: current interpreter)",
    )
    run_parser.add_argument(
        "--cwd",
        type=Path,
        metavar="PATH",
        help="working directory for pytest (default: nearest project directory)",
    )
    run_parser.add_argument(
        "--runs", type=_positive_int, default=30, help="number of pytest executions (default: 30)"
    )
    run_parser.add_argument(
        "--min-observations",
        type=_positive_int,
        default=2,
        metavar="N",
        help="minimum non-skipped observations required to classify a test as flaky (default: 2)",
    )
    run_parser.add_argument(
        "--seed",
        type=int,
        help="base seed; the value is stored and each run increments it by one",
    )
    _database_argument(run_parser)
    run_parser.add_argument(
        "--report",
        type=Path,
        default=Path("flaky-report.html"),
        help="HTML report output path (default: flaky-report.html)",
    )
    run_parser.add_argument(
        "--timeout",
        type=_positive_float,
        help="maximum seconds allowed for each pytest run",
    )
    run_parser.add_argument(
        "--json",
        action="store_true",
        help="print structured JSON including per-run and per-test observations",
    )
    run_parser.add_argument(
        "--fail-on",
        choices=("flaky", "broken", "any"),
        help="exit 1 when flaky, broken, or either classification is found",
    )

    history_parser = commands.add_parser(
        "history", help="list recent detection sessions saved in SQLite"
    )
    _database_argument(history_parser)
    history_parser.add_argument(
        "--limit", type=_positive_int, default=10, help="maximum sessions to show (default: 10)"
    )

    report_parser = commands.add_parser(
        "report", help="write an HTML report from a saved session"
    )
    report_parser.add_argument(
        "session_id",
        nargs="?",
        help="session ID to report; defaults to the most recent session",
    )
    _database_argument(report_parser)
    report_parser.add_argument(
        "--output",
        type=Path,
        default=Path("flaky-report.html"),
        help="HTML report output path (default: flaky-report.html)",
    )
    return parser


def _test_json(detection: DetectionRun, summary) -> dict:
    observations = []
    for run in detection.run_details:
        for result in run.tests:
            if result.test_id == summary.test_id:
                observations.append(
                    {
                        "run": run.run_number,
                        "seed": run.seed,
                        "outcome": result.outcome,
                        "duration_seconds": result.duration,
                        "message": result.message,
                        "completed": run.execution_error is None,
                    }
                )
    return {
        "test_id": summary.test_id,
        "classification": summary.classification,
        "passed": summary.passed,
        "failed": summary.failed,
        "skipped": summary.skipped,
        "observed": summary.executed,
        "observed_runs": summary.observed_runs,
        "runs_missing": summary.runs_missing(detection.completed_runs),
        "observation_status": summary.observation_status(detection.completed_runs),
        "minimum_observations": summary.minimum_observations,
        "failure_rate": summary.failure_rate,
        "historical_status": historical_status(detection, summary),
        "classification_history": [
            {
                "session_id": session.session_id,
                "started_at": session.started_at,
                "classification": (
                    session.summaries[summary.test_id].classification
                    if summary.test_id in session.summaries
                    else "not observed"
                ),
            }
            for session in detection.history
        ]
        + [
            {
                "session_id": detection.session_id,
                "started_at": "current",
                "classification": summary.classification,
            }
        ],
        "observations": observations,
    }


def _detection_json(detection: DetectionRun, report_path: Path) -> dict:
    return {
        "session_id": detection.session_id,
        "suite": detection.suite_path,
        "base_seed": detection.base_seed,
        "requested_runs": detection.requested_runs,
        "completed_runs": detection.completed_runs,
        "minimum_observations": detection.minimum_observations,
        "comparison_session_id": detection.comparison_session_id,
        "runs_without_test_results": detection.runs_without_test_results,
        "execution_error": detection.execution_error,
        "environment": detection.environment,
        "classifications": summaries_by_classification(detection),
        "runs": [
            {
                "run": run.run_number,
                "seed": run.seed,
                "return_code": run.return_code,
                "execution_error": run.execution_error,
                "completed": run.execution_error is None,
                "output": run.output,
                "tests": [
                    {
                        "test_id": result.test_id,
                        "outcome": result.outcome,
                        "duration_seconds": result.duration,
                        "message": result.message,
                    }
                    for result in run.tests
                ],
            }
            for run in detection.run_details
        ],
        "tests": [
            _test_json(detection, summary)
            for summary in sorted(
                detection.summaries.values(), key=lambda item: item.test_id.lower()
            )
        ],
        "html_report": str(report_path),
    }


def _print_detection(detection: DetectionRun, report_path: Path, database: Path) -> None:
    counts = summaries_by_classification(detection)
    print(
        "Completed {}/{} runs (base seed {}).".format(
            detection.completed_runs, detection.requested_runs, detection.base_seed
        )
    )
    print(
        "Tests: {stable} stable, {flaky} flaky, {broken} broken, "
        "{insufficient data} insufficient data, {not evaluated} not evaluated.".format(
            **counts
        )
    )
    print(
        "Minimum observations for flaky classification: {}.".format(
            detection.minimum_observations
        )
    )
    print(
        "Completed runs without test results: {}/{}.".format(
            detection.runs_without_test_results, detection.completed_runs
        )
    )
    for run in detection.run_details:
        test_count = len(run.tests)
        status = "error: {}".format(run.execution_error) if run.execution_error else (
            "pytest exit {}".format(run.return_code)
        )
        print(
            "Run {} (seed {}): {} tests, {}".format(
                run.run_number, run.seed, test_count, status
            )
        )
    for summary in sorted(
        detection.summaries.values(), key=lambda item: item.test_id.lower()
    ):
        print(
            "{}: {} ({}, missing {}/{} completed runs; pass {}, fail {}, skip {}, "
            "executed {}, failure rate {:.1f}%; {})".format(
                summary.test_id,
                summary.classification,
                summary.observation_status(detection.completed_runs),
                summary.runs_missing(detection.completed_runs),
                detection.completed_runs,
                summary.passed,
                summary.failed,
                summary.skipped,
                summary.executed,
                summary.failure_rate * 100,
                historical_status(detection, summary),
            )
        )
    print("HTML report: {}".format(report_path))
    print("SQLite results: {}".format(database))


def _print_history(database: Path, limit: int) -> None:
    database = database.expanduser().resolve()
    if not database.exists():
        print("No detection sessions found.")
        return
    with closing(sqlite3.connect(str(database))) as connection:
        has_sessions_table = connection.execute(
            """SELECT 1 FROM sqlite_master
               WHERE type = 'table' AND name = 'sessions'"""
        ).fetchone()
        rows = (
            connection.execute(
                """SELECT sessions.session_id, sessions.suite_path, sessions.base_seed,
                          sessions.requested_runs, sessions.started_at, sessions.status,
                          COUNT(runs.run_id)
                   FROM sessions LEFT JOIN runs USING (session_id)
                   GROUP BY sessions.session_id
                   ORDER BY sessions.started_at DESC LIMIT ?""",
                (limit,),
            ).fetchall()
            if has_sessions_table
            else []
        )
    if not rows:
        print("No detection sessions found.")
        return
    print("Session ID | Status | Runs | Base seed | Started | Suite")
    for session_id, suite, seed, requested, started, status, run_count in rows:
        print(
            "{} | {} | {}/{} | {} | {} | {}".format(
                session_id,
                status,
                run_count,
                requested,
                seed,
                started,
                suite,
            )
        )


def _validate_report_database_paths(database: Path, report: Path) -> None:
    resolved_database = database.expanduser().resolve()
    resolved_report = report.expanduser().resolve()
    if resolved_database == resolved_report:
        raise ValueError(
            "HTML report path must be different from the SQLite database path"
        )


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = build_parser()
    arguments, pytest_args = parser.parse_known_args(argv)
    if pytest_args and pytest_args[0] == "--":
        pytest_args = pytest_args[1:]
    if arguments.command != "run" and pytest_args:
        parser.error("unrecognized arguments: {}".format(" ".join(pytest_args)))
    try:
        if arguments.command == "run":
            _validate_report_database_paths(arguments.db, arguments.report)
            detection = run_detection(
                suite=arguments.suite,
                runs=arguments.runs,
                database=arguments.db,
                seed=arguments.seed,
                timeout=arguments.timeout,
                python_executable=arguments.python,
                minimum_observations=arguments.min_observations,
                working_directory=arguments.cwd,
                pytest_args=pytest_args,
            )
            report_path = write_report(detection, arguments.report)
            if arguments.json:
                print(json.dumps(_detection_json(detection, report_path), sort_keys=True))
            else:
                _print_detection(
                    detection, report_path, arguments.db.expanduser().resolve()
                )
            if detection.execution_error:
                print(
                    "Detection could not complete: {}".format(detection.execution_error),
                    file=sys.stderr,
                )
                return 2
            counts = summaries_by_classification(detection)
            if arguments.fail_on == "flaky" and counts["flaky"]:
                return 1
            if arguments.fail_on == "broken" and counts["broken"]:
                return 1
            if arguments.fail_on == "any" and (counts["flaky"] or counts["broken"]):
                return 1
            return 0
        if arguments.command == "history":
            _print_history(arguments.db, arguments.limit)
            return 0
        if arguments.command == "report":
            _validate_report_database_paths(arguments.db, arguments.output)
            detection = load_detection(arguments.db, arguments.session_id)
            report_path = write_report(detection, arguments.output)
            print("HTML report: {}".format(report_path))
            return 0
        parser.error("unknown command")
    except (OSError, ValueError, sqlite3.Error) as error:
        print("flaky: {}".format(error), file=sys.stderr)
        return 2
    return 2
