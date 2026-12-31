"""Data models and classification for detection results."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Dict, Iterable, List, Sequence


OUTCOMES = {"passed", "failed", "skipped"}


@dataclass(frozen=True)
class TestResult:
    test_id: str
    classname: str
    name: str
    outcome: str
    duration: float
    message: str = ""
    node_id: str = ""


@dataclass
class TestSummary:
    test_id: str
    classname: str
    name: str
    passed: int = 0
    failed: int = 0
    skipped: int = 0
    minimum_observations: int = 2

    @property
    def executed(self) -> int:
        return self.passed + self.failed

    @property
    def failure_rate(self) -> float:
        if self.executed == 0:
            return 0.0
        return self.failed / self.executed

    @property
    def observed_runs(self) -> int:
        return self.passed + self.failed + self.skipped

    def runs_missing(self, completed_runs: int) -> int:
        return max(0, completed_runs - self.observed_runs)

    def observation_status(self, completed_runs: int) -> str:
        if completed_runs < 1:
            return "no completed runs"
        if self.observed_runs == 0:
            return "consistently absent"
        if self.runs_missing(completed_runs):
            return "intermittently missing"
        if self.skipped and (self.passed or self.failed):
            return "intermittently skipped"
        if self.skipped:
            return "skipped in every completed run"
        return "present in every completed run"

    @property
    def classification(self) -> str:
        if self.executed == 0:
            return "not evaluated"
        if self.failed == 0:
            return "stable"
        if self.passed == 0:
            return "broken"
        if self.executed < self.minimum_observations:
            return "insufficient data"
        return "flaky"

    def add(self, outcome: str) -> None:
        if outcome not in OUTCOMES:
            raise ValueError("Unsupported test outcome: {}".format(outcome))
        setattr(self, outcome, getattr(self, outcome) + 1)


@dataclass
class RunDetail:
    run_number: int
    seed: int
    return_code: int | None
    tests: List[TestResult] = field(default_factory=list)
    execution_error: str | None = None
    output: str = ""


@dataclass
class SessionHistory:
    session_id: str
    started_at: str
    summaries: Dict[str, TestSummary] = field(default_factory=dict)
    environment: Dict[str, str] = field(default_factory=dict)


@dataclass
class DetectionRun:
    session_id: str
    base_seed: int
    requested_runs: int
    completed_runs: int
    summaries: Dict[str, TestSummary] = field(default_factory=dict)
    execution_error: str | None = None
    run_details: List[RunDetail] = field(default_factory=list)
    suite_path: str = ""
    minimum_observations: int = 2
    comparison_session_id: str | None = None
    previous_summaries: Dict[str, TestSummary] = field(default_factory=dict)
    session_status: str = "complete"
    history: List[SessionHistory] = field(default_factory=list)
    environment: Dict[str, str] = field(default_factory=dict)

    @property
    def runs_without_test_results(self) -> int:
        return sum(
            1
            for run in self.run_details
            if run.execution_error is None and not run.tests
        )


def aggregate_results(
    runs: Iterable[Sequence[TestResult]], minimum_observations: int = 2
) -> Dict[str, TestSummary]:
    summaries: Dict[str, TestSummary] = {}
    for results in runs:
        for result in results:
            summary = summaries.get(result.test_id)
            if summary is None:
                summary = TestSummary(
                    result.test_id,
                    result.classname,
                    result.name,
                    minimum_observations=minimum_observations,
                )
                summaries[result.test_id] = summary
            summary.add(result.outcome)
    return summaries
