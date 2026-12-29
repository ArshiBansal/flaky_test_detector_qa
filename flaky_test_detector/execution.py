"""Repeated pytest execution with seed and result persistence."""

from __future__ import annotations

import os
import secrets
import subprocess
import sys
import tempfile
import uuid
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Optional

from .junit import parse_junit
from .models import DetectionRun, RunDetail, TestResult
from .storage import (
    _create_session,
    _finish_session,
    _now,
    _record_run,
    initialize_database,
    load_detection,
)


def _pytest_target(target: Path) -> tuple[Path, str]:
    components = str(target).split("::")
    path_text = components[0]
    selectors = components[1:]
    if not path_text or any(not selector for selector in selectors):
        raise ValueError("Invalid pytest test node ID: {}".format(target))
    suite = Path(path_text).expanduser().resolve()
    if not suite.exists():
        raise ValueError("Test suite does not exist: {}".format(suite))
    pytest_target = str(suite)
    if selectors:
        pytest_target += "::" + "::".join(selectors)
    return suite, pytest_target


def run_detection(
    suite: Path,
    runs: int,
    database: Path,
    seed: Optional[int] = None,
    timeout: Optional[float] = None,
    python_executable: Optional[str] = None,
    minimum_observations: int = 2,
) -> DetectionRun:
    """Run pytest repeatedly, persist each run, and return aggregated results."""
    suite_path, pytest_target = _pytest_target(suite)
    database = database.expanduser().resolve()
    if runs < 1:
        raise ValueError("The number of runs must be at least 1")
    if minimum_observations < 1:
        raise ValueError("Minimum observations must be at least 1")
    if timeout is not None and timeout <= 0:
        raise ValueError("Timeout must be greater than 0 seconds")

    base_seed = seed if seed is not None else secrets.randbelow(2**31)
    session_id = str(uuid.uuid4())
    initialize_database(database)
    _create_session(
        database, session_id, pytest_target, base_seed, runs, minimum_observations
    )
    run_details: list[RunDetail] = []
    completed_runs = 0
    execution_error: Optional[str] = None
    package_root = str(Path(__file__).resolve().parent.parent)

    for run_number in range(1, runs + 1):
        run_seed = (base_seed + run_number - 1) % (2**32)
        started_at = _now()
        run_results: list[TestResult] = []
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
                pytest_target,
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
        completed_runs += 1

    status = "complete" if completed_runs == runs else "failed"
    _finish_session(database, session_id, status)
    return load_detection(database, session_id)
