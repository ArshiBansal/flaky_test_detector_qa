"""Compatibility imports for the detection implementation modules."""

from .execution import run_detection
from .junit import parse_junit
from .models import (
    DetectionRun,
    OUTCOMES,
    RunDetail,
    SessionHistory,
    TestResult,
    TestSummary,
    aggregate_results,
)
from .storage import initialize_database, load_detection

__all__ = [
    "DetectionRun",
    "OUTCOMES",
    "RunDetail",
    "SessionHistory",
    "TestResult",
    "TestSummary",
    "aggregate_results",
    "initialize_database",
    "load_detection",
    "parse_junit",
    "run_detection",
]
