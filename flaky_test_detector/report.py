"""Self-contained HTML report generation."""

from __future__ import annotations

import html
import json
import os
import re
import shlex
import subprocess
from pathlib import Path
from typing import Dict

from .core import DetectionRun, TestSummary
from .metadata import validate_environment_metadata
from .models import RunDetail, TestResult


def historical_status(run: DetectionRun, summary: TestSummary) -> str:
    if run.comparison_session_id is None:
        return "No prior session"
    previous = run.previous_summaries.get(summary.test_id)
    if previous is None:
        return "Newly flaky" if summary.classification == "flaky" else "New test"
    if summary.classification == "broken":
        if previous.classification == "broken":
            return "Consistently failing"
        if previous.classification == "flaky":
            return "Still failing"
        return "Newly failing"
    if summary.classification == "flaky":
        if previous is None or previous.classification != "flaky":
            return "Newly flaky"
        return "Still flaky"
    if previous is not None and previous.classification in ("flaky", "broken"):
        if summary.classification == "stable":
            return "Recovered"
        if summary.classification == "broken":
            return "Still failing"
        if summary.classification == "insufficient data":
            return "Insufficient data"
        if summary.classification == "not evaluated":
            return "Not evaluated"
    return "No change"


def _replay_command(
    run: DetectionRun, detail: RunDetail, result: TestResult
) -> str:
    python_executable = run.environment.get("python_executable")
    working_directory = run.environment.get("working_directory")
    if not python_executable or not working_directory or not result.node_id:
        return ""
    try:
        pytest_args = json.loads(run.environment.get("pytest_args_json", "[]"))
    except json.JSONDecodeError:
        pytest_args = []
    if not isinstance(pytest_args, list) or not all(
        isinstance(argument, str) for argument in pytest_args
    ):
        pytest_args = []

    command = [
        "flaky",
        "run",
        result.node_id,
        "--runs",
        "1",
        "--seed",
        str(detail.seed),
        "--python",
        python_executable,
        "--cwd",
        working_directory,
    ]
    command.extend(["--"] + pytest_args)
    return (
        subprocess.list2cmdline(command)
        if os.name == "nt"
        else shlex.join(command)
    )


def _dependency_manifest(environment: Dict[str, str]) -> str:
    packages = _parse_dependency_versions(environment)
    if packages is None:
        return "Invalid or unavailable dependency manifest metadata."
    return (
        "\n".join(
            "{}=={}".format(*package)
            for package in sorted(
                packages.values(), key=lambda item: item[0].casefold()
            )
        )
        if packages
        else "No installed distributions recorded."
    )


def _parse_dependency_versions(
    environment: Dict[str, str]
) -> dict[str, tuple[str, str]] | None:
    manifest_json = environment.get("dependency_manifest_json")
    if not manifest_json:
        return None
    try:
        packages = json.loads(manifest_json)
    except json.JSONDecodeError:
        return None
    if not isinstance(packages, list) or not all(
        isinstance(package, str) for package in packages
    ):
        return None
    versions = {}
    for package in packages:
        if "==" not in package:
            return None
        name, version = package.split("==", 1)
        if not name or not version:
            return None
        normalized_name = re.sub(r"[-_.]+", "-", name).casefold()
        versions[normalized_name] = (name, version)
    return versions


def _dependency_changes(run: DetectionRun, environment: Dict[str, str]) -> str:
    if not run.history:
        return "No prior session for comparison."
    current = _parse_dependency_versions(environment)
    previous = _parse_dependency_versions(run.history[-1].environment)
    if current is None or previous is None:
        return "Current or prior dependency manifest unavailable."

    changes = []
    for name in sorted(current.keys() | previous.keys()):
        current_package = current.get(name)
        previous_package = previous.get(name)
        if current_package is None:
            changes.append(
                "Removed: {}=={}".format(*previous_package)
            )
        elif previous_package is None:
            changes.append(
                "Added: {}=={}".format(*current_package)
            )
        elif current_package[1] != previous_package[1]:
            changes.append(
                "Changed: {}: {} -> {}".format(
                    current_package[0], previous_package[1], current_package[1]
                )
            )
    return "\n".join(changes) if changes else "No package version differences."


def _dependency_comparison(run: DetectionRun, environment: Dict[str, str]) -> str:
    current_fingerprint = environment.get("dependency_fingerprint")
    previous = run.history[-1] if run.history else None
    previous_fingerprint = (
        previous.environment.get("dependency_fingerprint") if previous else None
    )
    if not current_fingerprint:
        return "Current dependency fingerprint unavailable."
    if previous is None:
        return "No prior session for comparison."
    if not previous_fingerprint:
        return "Prior session has no dependency fingerprint."
    return (
        "Dependency versions match the prior session."
        if current_fingerprint == previous_fingerprint
        else "Dependency versions differ from the prior session."
    )


def _dependency_section(run: DetectionRun, environment: Dict[str, str]) -> str:
    previous = run.history[-1] if run.history else None
    current_fingerprint = environment.get("dependency_fingerprint", "")
    previous_fingerprint = (
        previous.environment.get("dependency_fingerprint") if previous else ""
    )
    if not current_fingerprint and not previous_fingerprint:
        return ""

    previous_label = (
        "{} · {}".format(previous.started_at[:10], previous.session_id[:8])
        if previous
        else "No prior session"
    )
    current_manifest = _dependency_manifest(environment)
    previous_manifest = (
        _dependency_manifest(previous.environment) if previous else ""
    )
    return """<h2>Dependency environment comparison</h2>
    <div class="card">
      <p class="meta">{}</p>
      <table><thead><tr><th>Session</th><th>Dependency fingerprint (SHA-256)</th></tr></thead>
      <tbody>
        <tr><td>Current</td><td><code>{}</code></td></tr>
        <tr><td>{}</td><td><code>{}</code></td></tr>
      </tbody></table>
      <details><summary>Package changes vs prior session</summary><pre>{}</pre></details>
      <details><summary>Show current dependency versions</summary><pre>{}</pre></details>
      <details><summary>Show prior dependency versions</summary><pre>{}</pre></details>
    </div>""".format(
        html.escape(_dependency_comparison(run, environment)),
        html.escape(current_fingerprint or "Not recorded"),
        html.escape(previous_label),
        html.escape(previous_fingerprint or "Not recorded"),
        html.escape(_dependency_changes(run, environment)),
        html.escape(current_manifest or "Not recorded"),
        html.escape(previous_manifest or "Not recorded"),
    )


def render_report(run: DetectionRun) -> str:
    rows = []
    for summary in sorted(run.summaries.values(), key=lambda item: item.test_id.lower()):
        classification = summary.classification
        observation_status = summary.observation_status(run.completed_runs)
        failure_details = []
        for detail in run.run_details:
            for result in detail.tests:
                if result.test_id != summary.test_id or result.outcome != "failed":
                    continue
                message = result.message or "No failure message was captured."
                replay = _replay_command(run, detail, result)
                replay_block = (
                    '<p>Replay this test:</p><pre>{}</pre>'.format(
                        html.escape(replay)
                    )
                    if replay
                    else ""
                )
                failure_details.append(
                    "<div><strong>Run {} · seed {}</strong><pre>{}</pre>{}</div>".format(
                        detail.run_number,
                        detail.seed,
                        html.escape(message),
                        replay_block,
                    )
                )
        failure_cell = (
            '<details><summary>{} failure{}</summary>{}</details>'.format(
                len(failure_details),
                "" if len(failure_details) == 1 else "s",
                "".join(failure_details),
            )
            if failure_details
            else "No failures"
        )
        rows.append(
            "<tr>"
            "<td>{}</td><td><span class=\"badge {}\">{}</span></td>"
            "<td><span class=\"badge status-{}\">{}</span></td>"
            "<td>{}</td><td>{}</td><td>{}</td><td>{}</td>"
            "<td>{}/{}</td><td>{:.1f}%</td><td>{}</td><td>{}</td>"
            "</tr>".format(
                html.escape(summary.test_id),
                classification.replace(" ", "-"),
                html.escape(classification.title()),
                observation_status.replace(" ", "-"),
                html.escape(observation_status.title()),
                summary.passed,
                summary.failed,
                summary.skipped,
                summary.executed,
                summary.runs_missing(run.completed_runs),
                run.completed_runs,
                summary.failure_rate * 100,
                html.escape(historical_status(run, summary)),
                failure_cell,
            )
        )
    if not rows:
        rows.append(
            '<tr><td colspan="11" class="empty">No test results were collected '
            'across {} completed runs.</td></tr>'.format(run.completed_runs)
        )

    run_status = (
        "Complete"
        if run.session_status == "complete" and not run.execution_error
        else "Incomplete"
    )
    error_block = ""
    if run.execution_error:
        error_block = '<div class="error">{}</div>'.format(
            html.escape(run.execution_error)
        )
    elif run.session_status != "complete":
        error_block = (
            '<div class="error">Detection session did not finish '
            '(persisted session status: {}).</div>'.format(
                html.escape(run.session_status)
            )
        )
    run_rows = []
    for detail in run.run_details:
        result = (
            "error: {}".format(detail.execution_error)
            if detail.execution_error
            else "pytest exit {}".format(detail.return_code)
        )
        output = (
            '<details><summary>Show output</summary><pre>{}</pre></details>'.format(
                html.escape(detail.output)
            )
            if detail.output
            else "No output captured"
        )
        run_rows.append(
            "<tr><td>{}</td><td>{}</td><td>{}</td><td>{}</td><td>{}</td></tr>".format(
                detail.run_number,
                detail.seed,
                len(detail.tests),
                html.escape(result),
                output,
            )
        )
    if not run_rows:
        run_rows.append('<tr><td colspan="5" class="empty">No run details available.</td></tr>')

    history_sessions = [
        (session.session_id, session.started_at, session.summaries)
        for session in run.history
    ]
    history_sessions.append((run.session_id, "Current session", run.summaries))
    history_headers = "".join(
        '<th title="{}">{}</th>'.format(
            html.escape("{} · {}".format(session_id, started_at)),
            html.escape(
                "Current"
                if session_id == run.session_id
                else "{} · {}".format(
                    started_at[:10], session_id[:8]
                )
            ),
        )
        for session_id, started_at, _ in history_sessions
    )
    history_rows = []
    for test_id in sorted(run.summaries, key=str.lower):
        cells = []
        for _, _, session_summaries in history_sessions:
            summary = session_summaries.get(test_id)
            value = summary.classification.title() if summary else "Not observed"
            cells.append("<td>{}</td>".format(html.escape(value)))
        history_rows.append(
            "<tr><td>{}</td>{}</tr>".format(
                html.escape(test_id), "".join(cells)
            )
        )
    if not history_rows:
        history_rows.append(
            '<tr><td colspan="{}" class="empty">No test classifications available.</td></tr>'.format(
                len(history_sessions) + 1
            )
        )
    classification_history = """<h2>Classification history</h2>
    <div class="card"><table><thead><tr><th>Test</th>{}</tr></thead>
      <tbody>{}</tbody></table></div>""".format(
        history_headers, "\n".join(history_rows)
    )
    environment = {}
    try:
        environment = validate_environment_metadata(run.environment)
    except ValueError as error:
        environment_section = (
            '<h2>Reproducibility environment</h2><div class="error">'
            "Invalid environment metadata: {}</div>"
        ).format(html.escape(str(error)))
    else:
        environment_rows = "".join(
            "<tr><th>{}</th><td>{}</td></tr>".format(
                html.escape(key.replace("_", " ").title()), html.escape(value)
            )
            for key, value in sorted(environment.items())
            if key
            not in {
                "pytest_args_json",
                "dependency_manifest_json",
                "dependency_fingerprint",
            }
        )
        environment_section = (
            """<h2>Reproducibility environment</h2>
    <div class="card"><table><tbody>{}</tbody></table></div>""".format(
                environment_rows
            )
            if environment_rows
            else ""
        )
    dependency_section = _dependency_section(run, environment)
    return """<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>Flaky Test Detection Report</title>
  <style>
    :root {{ color-scheme: light; font-family: system-ui, sans-serif; color: #24292f; }}
    body {{ margin: 0; background: #f6f8fa; }}
    main {{ max-width: 1050px; margin: 40px auto; padding: 0 20px; }}
    h1 {{ margin-bottom: 8px; }}
    .meta {{ color: #57606a; margin: 0 0 24px; }}
    .card {{ background: white; border: 1px solid #d0d7de; border-radius: 8px; overflow: hidden; }}
    table {{ width: 100%; border-collapse: collapse; }}
    th, td {{ padding: 12px 14px; border-bottom: 1px solid #d8dee4; text-align: left; }}
    th {{ background: #f6f8fa; }}
    tr:last-child td {{ border-bottom: 0; }}
    .badge {{ border-radius: 2em; font-size: 12px; font-weight: 600; padding: 3px 9px; }}
    .stable {{ background: #dafbe1; color: #116329; }}
    .flaky {{ background: #fff8c5; color: #7d4e00; }}
    .broken {{ background: #ffebe9; color: #a40e26; }}
    .not-evaluated {{ background: #eaeef2; color: #57606a; }}
    .insufficient-data {{ background: #eaeef2; color: #57606a; }}
    .status-present-in-every-completed-run {{ background: #dafbe1; color: #116329; }}
    .status-intermittently-missing, .status-intermittently-skipped {{ background: #fff8c5; color: #7d4e00; }}
    .status-consistently-absent, .status-no-completed-runs {{ background: #eaeef2; color: #57606a; }}
    .status-skipped-in-every-completed-run {{ background: #eaeef2; color: #57606a; }}
    .error {{ background: #ffebe9; border: 1px solid #ff8182; border-radius: 6px; margin: 16px 0; padding: 12px; white-space: pre-wrap; }}
    .empty {{ color: #57606a; text-align: center; }}
    details summary {{ cursor: pointer; }}
    details pre {{ max-width: 70vw; overflow: auto; white-space: pre-wrap; }}
    td pre {{ background: #f6f8fa; border-radius: 4px; padding: 8px; }}
    @media (max-width: 680px) {{ main {{ margin-top: 20px; padding: 0 10px; }} th, td {{ padding: 9px 7px; }} }}
  </style>
</head>
<body>
  <main>
    <h1>Flaky Test Detection Report</h1>
    <p class="meta">Status: {status} · Runs: {completed}/{requested} · Base seed: {seed}</p>
{error_block}
    <div class="card">
      <table>
        <thead><tr><th>Test</th><th>Classification</th><th>Observation status</th><th>Passed</th><th>Failed</th><th>Skipped</th><th>Executed</th><th>Missing runs</th><th>Failure rate</th><th>Compared with previous</th><th>Failure details and replay</th></tr></thead>
        <tbody>{rows}</tbody>
      </table>
    </div>
    <p class="meta">Completed runs without any test results: {runs_without_test_results}</p>
    <p class="meta">A flaky classification requires at least {minimum_observations} non-skipped observations. Rates use failed / (passed + failed); skipped observations are excluded.</p>
    {comparison_note}
    {classification_history}
    {environment_section}
    {dependency_section}
    <h2>Run details</h2>
    <div class="card">
      <table>
        <thead><tr><th>Run</th><th>Seed</th><th>Tests</th><th>Result</th><th>Pytest output</th></tr></thead>
        <tbody>{run_rows}</tbody>
      </table>
    </div>
  </main>
</body>
</html>
""".format(
        status=run_status,
        completed=run.completed_runs,
        requested=run.requested_runs,
        seed=run.base_seed,
        runs_without_test_results=run.runs_without_test_results,
        minimum_observations=run.minimum_observations,
        comparison_note=(
            '<p class="meta">Comparison session: {}</p>'.format(
                html.escape(run.comparison_session_id)
            )
            if run.comparison_session_id
            else ""
        ),
        classification_history=classification_history,
        environment_section=environment_section,
        dependency_section=dependency_section,
        error_block=error_block,
        rows="\n".join(rows),
        run_rows="\n".join(run_rows),
    )


def write_report(run: DetectionRun, report_path: Path) -> Path:
    report_path = report_path.expanduser().resolve()
    report_path.parent.mkdir(parents=True, exist_ok=True)
    report_path.write_text(render_report(run), encoding="utf-8")
    return report_path


def summaries_by_classification(run: DetectionRun) -> Dict[str, int]:
    counts = {
        "stable": 0,
        "flaky": 0,
        "broken": 0,
        "insufficient data": 0,
        "not evaluated": 0,
    }
    for summary in run.summaries.values():
        counts[summary.classification] += 1
    return counts
