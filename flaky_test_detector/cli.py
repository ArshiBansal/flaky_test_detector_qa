"""Command-line interface for flaky test detection."""

import argparse
import math
import sqlite3
import sys
from pathlib import Path
from typing import Optional, Sequence

from .core import run_detection
from .report import summaries_by_classification, write_report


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


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="flaky",
        description="Detect flaky pytest tests by running a suite repeatedly.",
    )
    commands = parser.add_subparsers(dest="command", required=True)
    run_parser = commands.add_parser("run", help="run repeated-test detection")
    run_parser.add_argument("suite", type=Path, help="pytest test file or directory")
    run_parser.add_argument("--runs", type=_positive_int, default=30)
    run_parser.add_argument("--seed", type=int, help="base seed for reproducible runs")
    run_parser.add_argument(
        "--db",
        type=Path,
        default=Path(".flaky") / "results.sqlite3",
        help="SQLite results database (default: .flaky/results.sqlite3)",
    )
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
    return parser


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = build_parser()
    arguments = parser.parse_args(argv)
    if arguments.command != "run":
        parser.error("unknown command")
    try:
        detection = run_detection(
            suite=arguments.suite,
            runs=arguments.runs,
            database=arguments.db,
            seed=arguments.seed,
            timeout=arguments.timeout,
        )
        report_path = write_report(detection, arguments.report)
    except (OSError, ValueError, sqlite3.Error) as error:
        print("flaky: {}".format(error), file=sys.stderr)
        return 2

    counts = summaries_by_classification(detection)
    print(
        "Completed {}/{} runs (seed {}).".format(
            detection.completed_runs, detection.requested_runs, detection.base_seed
        )
    )
    print(
        "Tests: {stable} stable, {flaky} flaky, {broken} broken, "
        "{not evaluated} not evaluated.".format(**counts)
    )
    print("HTML report: {}".format(report_path))
    print("SQLite results: {}".format(arguments.db.expanduser().resolve()))
    if detection.execution_error:
        print("Detection could not complete: {}".format(detection.execution_error), file=sys.stderr)
        return 2
    return 0
