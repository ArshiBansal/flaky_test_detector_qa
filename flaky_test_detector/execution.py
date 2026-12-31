"""Repeated pytest execution with seed and result persistence."""

from __future__ import annotations

import json
import math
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
from .metadata import validate_environment_metadata
from .models import DetectionRun, RunDetail, TestResult
from .storage import (
    _create_session,
    _finish_session,
    _now,
    _record_run,
    _update_session_environment,
    initialize_database,
    load_detection,
)


def _validate_sqlite_integer(value: int, name: str) -> None:
    if not isinstance(value, int) or isinstance(value, bool):
        raise ValueError("{} must be an integer".format(name))
    if value < -(2**63) or value > 2**63 - 1:
        raise ValueError("{} must fit in a signed 64-bit integer".format(name))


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


def _pytest_working_directory(suite: Path) -> Path:
    directory = suite if suite.is_dir() else suite.parent
    project_markers = (
        ".git",
        "pytest.ini",
        ".pytest.ini",
        "pyproject.toml",
        "tox.ini",
        "setup.cfg",
        "setup.py",
    )
    for candidate in (directory, *directory.parents):
        if any((candidate / marker).exists() for marker in project_markers):
            return candidate
    return directory


def _process_output(output: object) -> str:
    if output is None:
        return ""
    if isinstance(output, bytes):
        return output.decode("utf-8", errors="replace")
    return str(output)


def run_detection(
    suite: Path,
    runs: int,
    database: Path,
    seed: Optional[int] = None,
    timeout: Optional[float] = None,
    python_executable: Optional[str] = None,
    minimum_observations: int = 2,
    working_directory: Optional[Path] = None,
    pytest_args: Optional[list[str]] = None,
) -> DetectionRun:
    """Run pytest repeatedly, persist each run, and return aggregated results."""
    suite_path, pytest_target = _pytest_target(suite)
    database = database.expanduser().resolve()
    if runs < 1:
        raise ValueError("The number of runs must be at least 1")
    if minimum_observations < 1:
        raise ValueError("Minimum observations must be at least 1")
    if timeout is not None:
        try:
            finite_timeout = math.isfinite(timeout)
        except (OverflowError, TypeError):
            finite_timeout = False
        if not finite_timeout or timeout <= 0:
            raise ValueError("Timeout must be a finite number greater than 0 seconds")
    _validate_sqlite_integer(runs, "The number of runs")
    _validate_sqlite_integer(minimum_observations, "Minimum observations")
    if seed is not None:
        _validate_sqlite_integer(seed, "Seed")

    base_seed = seed if seed is not None else secrets.randbelow(2**31)
    _validate_sqlite_integer(base_seed + runs - 1, "Final run seed")
    pytest_cwd = (
        Path(working_directory).expanduser().resolve()
        if working_directory is not None
        else _pytest_working_directory(suite_path)
    )
    if not pytest_cwd.is_dir():
        raise ValueError("Pytest working directory is not a directory: {}".format(pytest_cwd))
    pytest_args = list(pytest_args or [])
    session_id = str(uuid.uuid4())
    initialize_database(database)
    _create_session(
        database, session_id, pytest_target, base_seed, runs, minimum_observations
    )
    run_details: list[RunDetail] = []
    completed_runs = 0
    execution_error: Optional[str] = None
    environment_metadata: dict[str, str] = {}
    cached_dependency_manifest: Optional[str] = None
    package_root = str(Path(__file__).resolve().parent.parent)

    for run_number in range(1, runs + 1):
        run_seed = base_seed + run_number - 1
        started_at = _now()
        run_results: list[TestResult] = []
        return_code: Optional[int] = None
        run_output = ""
        with tempfile.TemporaryDirectory(prefix="flaky-test-") as temporary_directory:
            junit_path = Path(temporary_directory) / "results.xml"
            metadata_path = Path(temporary_directory) / "environment.json"
            environment = os.environ.copy()
            environment["FLAKY_TEST_SEED"] = str(run_seed)
            environment["FLAKY_TEST_METADATA_FILE"] = str(metadata_path)
            environment.pop("FLAKY_TEST_DEPENDENCY_MANIFEST", None)
            if cached_dependency_manifest is not None:
                environment["FLAKY_TEST_DEPENDENCY_MANIFEST"] = (
                    cached_dependency_manifest
                )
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
            ] + pytest_args
            metadata_invalid = False
            try:
                process = subprocess.run(
                    command,
                    cwd=str(pytest_cwd),
                    env=environment,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.STDOUT,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                    timeout=timeout,
                    check=False,
                )
                return_code = process.returncode
                run_output = _process_output(process.stdout)
                if junit_path.exists():
                    run_results = parse_junit(junit_path)
                if return_code not in (0, 1):
                    execution_error = (
                        "pytest could not complete run {} (exit code {}).\n{}"
                        .format(run_number, return_code, run_output[-4000:])
                    )
                elif not junit_path.exists():
                    execution_error = "pytest did not produce JUnit XML for run {}.".format(
                        run_number
                    )
            except subprocess.TimeoutExpired as error:
                run_output = _process_output(error.stdout)
                execution_error = "pytest run {} exceeded the {} second timeout.".format(
                    run_number, timeout
                )
            except OSError as error:
                execution_error = "Could not execute pytest: {}".format(error)
            except ET.ParseError as error:
                execution_error = "Could not parse JUnit XML for run {}: {}".format(
                    run_number, error
                )
            if metadata_path.exists():
                try:
                    environment_metadata = validate_environment_metadata(
                        json.loads(metadata_path.read_text(encoding="utf-8"))
                    )
                except (OSError, ValueError) as error:
                    metadata_invalid = True
                    execution_error = (
                        "Could not read valid pytest environment metadata for run {}: {}"
                        .format(run_number, error)
                    )

        if not metadata_invalid:
            environment_metadata.setdefault("python_executable", command[0])
            environment_metadata["working_directory"] = str(pytest_cwd)
            environment_metadata["pytest_args_json"] = json.dumps(pytest_args)
            cached_dependency_manifest = environment_metadata.get(
                "dependency_manifest_json", cached_dependency_manifest
            )

        if environment_metadata:
            _update_session_environment(
                database, session_id, json.dumps(environment_metadata, sort_keys=True)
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
            run_output,
        )
        run_details.append(
            RunDetail(
                run_number=run_number,
                seed=run_seed,
                return_code=return_code,
                tests=list(run_results),
                execution_error=execution_error,
                output=run_output,
            )
        )
        if execution_error:
            break
        completed_runs += 1

    status = "complete" if completed_runs == runs else "failed"
    _finish_session(database, session_id, status)
    return load_detection(database, session_id)
