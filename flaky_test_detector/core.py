"""Result parsing, classification, persistence, and repeated pytest execution."""

from __future__ import annotations

import os
import secrets
import sqlite3
import subprocess
import sys
import tempfile
import uuid
import xml.etree.ElementTree as ET
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Dict, Iterable, Iterator, List, Optional, Sequence


OUTCOMES = {"passed", "failed", "skipped"}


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


def _local_name(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


@dataclass(frozen=True)
class TestResult:
    test_id: str
    classname: str
    name: str
    outcome: str
    duration: float
    message: str = ""


@dataclass
class TestSummary:
    test_id: str
    classname: str
    name: str
    passed: int = 0
    failed: int = 0
    skipped: int = 0

    @property
    def executed(self) -> int:
        return self.passed + self.failed

    @property
    def failure_rate(self) -> float:
        if self.executed == 0:
            return 0.0
        return self.failed / self.executed

    @property
    def classification(self) -> str:
        if self.executed == 0:
            return "not evaluated"
        if self.failed == 0:
            return "stable"
        if self.passed == 0:
            return "broken"
        return "flaky"

    def add(self, outcome: str) -> None:
        if outcome not in OUTCOMES:
            raise ValueError("Unsupported test outcome: {}".format(outcome))
        setattr(self, outcome, getattr(self, outcome) + 1)


def parse_junit(xml_path: Path) -> List[TestResult]:
    """Parse pytest's JUnit XML output into normalized per-test observations."""
    root = ET.parse(str(xml_path)).getroot()
    results: List[TestResult] = []
    for element in root.iter():
        if _local_name(element.tag) != "testcase":
            continue
        classname = element.attrib.get("classname", "")
        name = element.attrib.get("name", "<unnamed>")
        test_id = "{}::{}".format(classname, name) if classname else name
        children = {_local_name(child.tag): child for child in element}
        failure = children.get("failure")
        if failure is None:
            failure = children.get("error")
        skipped = children.get("skipped")
        if failure is not None:
            outcome = "failed"
            message = failure.attrib.get("message", "") or (failure.text or "")
        elif skipped is not None:
            outcome = "skipped"
            message = skipped.attrib.get("message", "") or (skipped.text or "")
        else:
            outcome = "passed"
            message = ""
        try:
            duration = max(0.0, float(element.attrib.get("time", "0")))
        except ValueError:
            duration = 0.0
        results.append(TestResult(test_id, classname, name, outcome, duration, message.strip()))
    return results


def aggregate_results(runs: Iterable[Sequence[TestResult]]) -> Dict[str, TestSummary]:
    summaries: Dict[str, TestSummary] = {}
    for results in runs:
        for result in results:
            summary = summaries.get(result.test_id)
            if summary is None:
                summary = TestSummary(result.test_id, result.classname, result.name)
                summaries[result.test_id] = summary
            summary.add(result.outcome)
    return summaries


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
                PRIMARY KEY (run_id, test_id)
            );
            """
        )


def _create_session(
    database: Path, session_id: str, suite: Path, seed: int, requested_runs: int
) -> None:
    with _connect(database) as connection:
        connection.execute(
            """INSERT INTO sessions
               (session_id, suite_path, base_seed, requested_runs, started_at, status)
               VALUES (?, ?, ?, ?, ?, 'running')""",
            (session_id, str(suite), seed, requested_runs, _now()),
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
) -> None:
    with _connect(database) as connection:
        cursor = connection.execute(
            """INSERT INTO runs
               (session_id, run_number, seed, started_at, completed_at, return_code, execution_error)
               VALUES (?, ?, ?, ?, ?, ?, ?)""",
            (session_id, run_number, seed, started_at, _now(), return_code, execution_error),
        )
        run_id = cursor.lastrowid
        connection.executemany(
            """INSERT INTO test_results
               (run_id, test_id, classname, test_name, outcome, duration, message)
               VALUES (?, ?, ?, ?, ?, ?, ?)""",
            [
                (
                    run_id,
                    result.test_id,
                    result.classname,
                    result.name,
                    result.outcome,
                    result.duration,
                    result.message,
                )
                for result in results
            ],
        )


def _finish_session(database: Path, session_id: str, status: str) -> None:
    with _connect(database) as connection:
        connection.execute(
            "UPDATE sessions SET completed_at = ?, status = ? WHERE session_id = ?",
            (_now(), status, session_id),
        )


@dataclass
class DetectionRun:
    session_id: str
    base_seed: int
    requested_runs: int
    completed_runs: int
    summaries: Dict[str, TestSummary] = field(default_factory=dict)
    execution_error: Optional[str] = None
    run_details: List["RunDetail"] = field(default_factory=list)
    suite_path: str = ""


@dataclass
class RunDetail:
    run_number: int
    seed: int
    return_code: Optional[int]
    tests: List[TestResult] = field(default_factory=list)
    execution_error: Optional[str] = None


def run_detection(
    suite: Path,
    runs: int,
    database: Path,
    seed: Optional[int] = None,
    timeout: Optional[float] = None,
    python_executable: Optional[str] = None,
) -> DetectionRun:
    """Run pytest repeatedly, persist each run, and return aggregated results."""
    suite = suite.expanduser().resolve()
    database = database.expanduser().resolve()
    if not suite.exists():
        raise ValueError("Test suite does not exist: {}".format(suite))
    if runs < 1:
        raise ValueError("The number of runs must be at least 1")
    if timeout is not None and timeout <= 0:
        raise ValueError("Timeout must be greater than 0 seconds")

    base_seed = seed if seed is not None else secrets.randbelow(2**31)
    session_id = str(uuid.uuid4())
    initialize_database(database)
    _create_session(database, session_id, suite, base_seed, runs)
    all_results: List[Sequence[TestResult]] = []
    run_details: List[RunDetail] = []
    completed_runs = 0
    execution_error: Optional[str] = None
    package_root = str(Path(__file__).resolve().parent.parent)

    for run_number in range(1, runs + 1):
        run_seed = (base_seed + run_number - 1) % (2**32)
        started_at = _now()
        run_results: List[TestResult] = []
        return_code: Optional[int] = None
        with tempfile.TemporaryDirectory(prefix="flaky-test-") as temporary_directory:
            junit_path = Path(temporary_directory) / "results.xml"
            environment = os.environ.copy()
            environment["FLAKY_TEST_SEED"] = str(run_seed)
            old_pythonpath = environment.get("PYTHONPATH", "")
            environment["PYTHONPATH"] = package_root + (
                os.pathsep + old_pythonpath if old_pythonpath else ""
            )
            command = [
                python_executable if python_executable is not None else sys.executable,
                "-m",
                "pytest",
                str(suite),
                "--junitxml",
                str(junit_path),
                "-p",
                "flaky_test_detector.pytest_plugin",
            ]
            try:
                process = subprocess.run(
                    command,
                    cwd=str(Path.cwd()),
                    env=environment,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.STDOUT,
                    text=True,
                    timeout=timeout,
                    check=False,
                )
                return_code = process.returncode
                if junit_path.exists():
                    run_results = parse_junit(junit_path)
                if return_code not in (0, 1):
                    execution_error = (
                        "pytest could not complete run {} (exit code {}).\n{}"
                        .format(run_number, return_code, process.stdout[-4000:])
                    )
                elif not junit_path.exists():
                    execution_error = "pytest did not produce JUnit XML for run {}.".format(
                        run_number
                    )
            except subprocess.TimeoutExpired:
                execution_error = "pytest run {} exceeded the {} second timeout.".format(
                    run_number, timeout
                )
            except OSError as error:
                execution_error = "Could not execute pytest: {}".format(error)
            except ET.ParseError as error:
                execution_error = "Could not parse JUnit XML for run {}: {}".format(
                    run_number, error
                )

        _record_run(
            database,
            session_id,
            run_number,
            run_seed,
            started_at,
            return_code,
            execution_error if execution_error else None,
            run_results,
        )
        run_details.append(
            RunDetail(
                run_number=run_number,
                seed=run_seed,
                return_code=return_code,
                tests=list(run_results),
                execution_error=execution_error,
            )
        )
        if execution_error:
            break
        all_results.append(run_results)
        completed_runs += 1

    status = "complete" if completed_runs == runs else "failed"
    _finish_session(database, session_id, status)
    return DetectionRun(
        session_id=session_id,
        base_seed=base_seed,
        requested_runs=runs,
        completed_runs=completed_runs,
        summaries=aggregate_results(all_results),
        execution_error=execution_error,
        run_details=run_details,
        suite_path=str(suite),
    )


def load_detection(database: Path, session_id: Optional[str] = None) -> DetectionRun:
    """Load a persisted detection session, defaulting to the most recent one."""
    database = database.expanduser().resolve()
    with _connect(database) as connection:
        if session_id is None:
            session = connection.execute(
                """SELECT session_id, suite_path, base_seed, requested_runs
                   FROM sessions ORDER BY started_at DESC LIMIT 1"""
            ).fetchone()
        else:
            session = connection.execute(
                """SELECT session_id, suite_path, base_seed, requested_runs
                   FROM sessions WHERE session_id = ?""",
                (session_id,),
            ).fetchone()
        if session is None:
            raise ValueError(
                "No detection session found{}".format(
                    " for ID {}".format(session_id) if session_id else ""
                )
            )
        stored_session_id, suite_path, base_seed, requested_runs = session
        rows = connection.execute(
            """SELECT runs.run_number, runs.seed, runs.return_code,
                      runs.execution_error, test_results.test_id,
                      test_results.classname, test_results.test_name,
                      test_results.outcome, test_results.duration,
                      test_results.message
               FROM runs LEFT JOIN test_results USING (run_id)
               WHERE runs.session_id = ?
               ORDER BY runs.run_number, test_results.test_id""",
            (stored_session_id,),
        ).fetchall()

    run_details: List[RunDetail] = []
    for row in rows:
        run_number, run_seed, return_code, run_error = row[:4]
        if not run_details or run_details[-1].run_number != run_number:
            run_details.append(
                RunDetail(run_number, run_seed, return_code, execution_error=run_error)
            )
        if row[4] is not None:
            run_details[-1].tests.append(TestResult(*row[4:]))

    test_summaries = aggregate_results([item.tests for item in run_details])
    execution_error = next(
        (item.execution_error for item in run_details if item.execution_error), None
    )
    completed_runs = sum(1 for item in run_details if item.execution_error is None)
    return DetectionRun(
        session_id=stored_session_id,
        base_seed=base_seed,
        requested_runs=requested_runs,
        completed_runs=completed_runs,
        summaries=test_summaries,
        execution_error=execution_error,
        run_details=run_details,
        suite_path=suite_path,
    )
