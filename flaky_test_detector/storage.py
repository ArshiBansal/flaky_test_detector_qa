"""SQLite persistence and reconstruction of detection sessions."""

from __future__ import annotations

import json
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterator, List, Optional, Sequence

from .metadata import validate_environment_metadata
from .models import (
    DetectionRun,
    RunDetail,
    SessionHistory,
    TestResult,
    TestSummary,
    aggregate_results,
)


@contextmanager
def _connect(database: Path) -> Iterator[sqlite3.Connection]:
    connection = sqlite3.connect(str(database))
    connection.execute("PRAGMA foreign_keys = ON")
    try:
        yield connection
        connection.commit()
    except Exception:
        connection.rollback()
        raise
    finally:
        connection.close()


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def initialize_database(database: Path) -> None:
    database.parent.mkdir(parents=True, exist_ok=True)
    with _connect(database) as connection:
        connection.executescript(
            """
            CREATE TABLE IF NOT EXISTS sessions (
                session_id TEXT PRIMARY KEY,
                suite_path TEXT NOT NULL,
                base_seed INTEGER NOT NULL,
                requested_runs INTEGER NOT NULL,
                minimum_observations INTEGER NOT NULL DEFAULT 2,
                environment_json TEXT NOT NULL DEFAULT '{}',
                started_at TEXT NOT NULL,
                completed_at TEXT,
                status TEXT NOT NULL CHECK (status IN ('running', 'complete', 'failed'))
            );
            CREATE TABLE IF NOT EXISTS runs (
                run_id INTEGER PRIMARY KEY AUTOINCREMENT,
                session_id TEXT NOT NULL REFERENCES sessions(session_id),
                run_number INTEGER NOT NULL,
                seed INTEGER NOT NULL,
                started_at TEXT NOT NULL,
                completed_at TEXT NOT NULL,
                return_code INTEGER,
                execution_error TEXT,
                output TEXT NOT NULL DEFAULT '',
                UNIQUE (session_id, run_number)
            );
            CREATE TABLE IF NOT EXISTS test_results (
                run_id INTEGER NOT NULL REFERENCES runs(run_id),
                test_id TEXT NOT NULL,
                classname TEXT NOT NULL,
                test_name TEXT NOT NULL,
                outcome TEXT NOT NULL CHECK (outcome IN ('passed', 'failed', 'skipped')),
                duration REAL NOT NULL,
                message TEXT NOT NULL,
                node_id TEXT NOT NULL DEFAULT '',
                PRIMARY KEY (run_id, test_id)
            );
            """
        )
        session_columns = {
            row[1] for row in connection.execute("PRAGMA table_info(sessions)")
        }
        if "minimum_observations" not in session_columns:
            connection.execute(
                "ALTER TABLE sessions ADD COLUMN minimum_observations INTEGER NOT NULL DEFAULT 2"
            )
        if "environment_json" not in session_columns:
            connection.execute(
                "ALTER TABLE sessions ADD COLUMN environment_json TEXT NOT NULL DEFAULT '{}'"
            )
        run_columns = {
            row[1] for row in connection.execute("PRAGMA table_info(runs)")
        }
        if "output" not in run_columns:
            connection.execute(
                "ALTER TABLE runs ADD COLUMN output TEXT NOT NULL DEFAULT ''"
            )
        result_columns = {
            row[1] for row in connection.execute("PRAGMA table_info(test_results)")
        }
        if "node_id" not in result_columns:
            connection.execute(
                "ALTER TABLE test_results ADD COLUMN node_id TEXT NOT NULL DEFAULT ''"
            )


def _create_session(
    database: Path,
    session_id: str,
    suite_target: str,
    seed: int,
    requested_runs: int,
    minimum_observations: int,
) -> None:
    with _connect(database) as connection:
        connection.execute(
            """INSERT INTO sessions
               (session_id, suite_path, base_seed, requested_runs,
                minimum_observations, started_at, status)
               VALUES (?, ?, ?, ?, ?, ?, 'running')""",
            (
                session_id,
                suite_target,
                seed,
                requested_runs,
                minimum_observations,
                _now(),
            ),
        )


def _record_run(
    database: Path,
    session_id: str,
    run_number: int,
    seed: int,
    started_at: str,
    return_code: Optional[int],
    execution_error: Optional[str],
    results: Sequence[TestResult],
    output: str = "",
) -> None:
    with _connect(database) as connection:
        cursor = connection.execute(
            """INSERT INTO runs
               (session_id, run_number, seed, started_at, completed_at, return_code,
                execution_error, output)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
            (
                session_id,
                run_number,
                seed,
                started_at,
                _now(),
                return_code,
                execution_error,
                output,
            ),
        )
        run_id = cursor.lastrowid
        connection.executemany(
            """INSERT INTO test_results
               (run_id, test_id, classname, test_name, outcome, duration, message,
                node_id)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
            [
                (
                    run_id,
                    result.test_id,
                    result.classname,
                    result.name,
                    result.outcome,
                    result.duration,
                    result.message,
                    result.node_id,
                )
                for result in results
            ],
        )


def _update_session_environment(
    database: Path, session_id: str, environment_json: str
) -> None:
    with _connect(database) as connection:
        connection.execute(
            "UPDATE sessions SET environment_json = ? WHERE session_id = ?",
            (environment_json, session_id),
        )


def _finish_session(database: Path, session_id: str, status: str) -> None:
    with _connect(database) as connection:
        connection.execute(
            "UPDATE sessions SET completed_at = ?, status = ? WHERE session_id = ?",
            (_now(), status, session_id),
        )


def load_detection(database: Path, session_id: Optional[str] = None) -> DetectionRun:
    """Load a persisted detection session, defaulting to the most recent one."""
    database = database.expanduser().resolve()
    initialize_database(database)
    with _connect(database) as connection:
        if session_id is None:
            session = connection.execute(
                """SELECT session_id, suite_path, base_seed, requested_runs,
                          minimum_observations, started_at, status, environment_json
                   FROM sessions ORDER BY started_at DESC LIMIT 1"""
            ).fetchone()
        else:
            session = connection.execute(
                """SELECT session_id, suite_path, base_seed, requested_runs,
                          minimum_observations, started_at, status, environment_json
                   FROM sessions WHERE session_id = ?""",
                (session_id,),
            ).fetchone()
        if session is None:
            raise ValueError(
                "No detection session found{}".format(
                    " for ID {}".format(session_id) if session_id else ""
                )
            )
        (
            stored_session_id,
            suite_path,
            base_seed,
            requested_runs,
            minimum_observations,
            started_at,
            session_status,
            environment_json,
        ) = session
        try:
            environment_metadata = json.loads(environment_json)
        except (TypeError, json.JSONDecodeError) as error:
            raise ValueError(
                "Invalid persisted environment metadata: expected valid JSON"
            ) from error
        try:
            environment_metadata = validate_environment_metadata(environment_metadata)
        except ValueError as error:
            raise ValueError(
                "Invalid persisted environment metadata: {}".format(error)
            ) from error
        rows = connection.execute(
            """SELECT runs.run_number, runs.seed, runs.return_code,
                      runs.execution_error, runs.output, test_results.test_id,
                      test_results.classname, test_results.test_name,
                      test_results.outcome, test_results.duration,
                      test_results.message, test_results.node_id
               FROM runs LEFT JOIN test_results USING (run_id)
               WHERE runs.session_id = ?
               ORDER BY runs.run_number, test_results.test_id""",
            (stored_session_id,),
        ).fetchall()
        prior_sessions = connection.execute(
            """SELECT session_id, minimum_observations, started_at, environment_json
               FROM sessions WHERE suite_path = ? AND status = 'complete'
               AND started_at < ? ORDER BY started_at""",
            (suite_path, started_at),
        ).fetchall()
        history: list[SessionHistory] = []
        previous_summaries: dict[str, TestSummary] = {}
        previous_session_id = None
        for (
            prior_session_id,
            prior_minimum_observations,
            prior_started_at,
            prior_environment_json,
        ) in prior_sessions:
            try:
                prior_environment = json.loads(prior_environment_json)
            except (TypeError, json.JSONDecodeError) as error:
                raise ValueError(
                    "Invalid persisted environment metadata for prior session {}: "
                    "expected valid JSON".format(prior_session_id)
                ) from error
            try:
                prior_environment = validate_environment_metadata(prior_environment)
            except ValueError as error:
                raise ValueError(
                    "Invalid persisted environment metadata for prior session {}: "
                    "{}".format(prior_session_id, error)
                ) from error
            previous_rows = connection.execute(
                """SELECT test_results.test_id, test_results.classname,
                          test_results.test_name, test_results.outcome,
                          test_results.duration, test_results.message
                   FROM runs JOIN test_results USING (run_id)
                   WHERE runs.session_id = ? AND runs.execution_error IS NULL
                   ORDER BY runs.run_number""",
                (prior_session_id,),
            ).fetchall()
            previous_results = [TestResult(*row) for row in previous_rows]
            prior_summaries = aggregate_results(
                [previous_results], prior_minimum_observations
            )
            history.append(
                SessionHistory(
                    prior_session_id,
                    prior_started_at,
                    prior_summaries,
                    prior_environment,
                )
            )
        if history:
            previous_session_id = history[-1].session_id
            previous_summaries = history[-1].summaries

    run_details: List[RunDetail] = []
    for row in rows:
        run_number, run_seed, return_code, run_error, output = row[:5]
        if not run_details or run_details[-1].run_number != run_number:
            run_details.append(
                RunDetail(
                    run_number,
                    run_seed,
                    return_code,
                    execution_error=run_error,
                    output=output,
                )
            )
        if row[5] is not None:
            run_details[-1].tests.append(TestResult(*row[5:]))

    completed_run_details = [
        item for item in run_details if item.execution_error is None
    ]
    test_summaries = aggregate_results(
        [item.tests for item in completed_run_details], minimum_observations
    )
    for past_session in history:
        for test_id, previous_summary in past_session.summaries.items():
            if test_id not in test_summaries:
                test_summaries[test_id] = TestSummary(
                    test_id,
                    previous_summary.classname,
                    previous_summary.name,
                    minimum_observations=minimum_observations,
                )
    execution_error = next(
        (item.execution_error for item in run_details if item.execution_error), None
    )
    completed_runs = len(completed_run_details)
    return DetectionRun(
        session_id=stored_session_id,
        base_seed=base_seed,
        requested_runs=requested_runs,
        completed_runs=completed_runs,
        summaries=test_summaries,
        execution_error=execution_error,
        run_details=run_details,
        suite_path=suite_path,
        minimum_observations=minimum_observations,
        comparison_session_id=previous_session_id,
        previous_summaries=previous_summaries,
        session_status=session_status,
        history=history,
        environment=environment_metadata,
    )
