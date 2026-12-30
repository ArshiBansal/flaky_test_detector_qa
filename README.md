# Flaky Test Detector

A Python 3 command-line tool that runs a pytest suite repeatedly, randomizes test order with a recorded seed on every run, stores JUnit outcomes in SQLite, compares sessions for the same suite, and generates a standalone HTML report.

## Requirements

- Python 3.11 or newer
- pytest 7.0 or newer (declared in `pyproject.toml`)

Install the project and its declared runtime dependency in your own environment:

```shell
python -m pip install .
```

No dashboard, hosted service, machine learning, parallel execution, or alerting is included.

## Run detection

From a source checkout:

```shell
python flaky.py run tests/ --runs 30
```

Or, after installation:

```shell
flaky run tests/ --runs 30
```

The command runs pytest in a fresh subprocess for every iteration. Each iteration gets a different seed, printed in the summary and persisted with its results. The seed randomizes collection order; the detector also seeds Python's `random` module and, when installed, NumPy's `numpy.random` separately for each test. Pytest runs from the nearest project directory containing or above the suite (identified by a pytest or project marker), or from the suite directory when no marker exists, so relative test-data paths do not depend on the directory from which an absolute suite path was invoked. Set `--seed` to replay the same seed sequence.

```shell
python flaky.py run sample_tests/ --runs 10 --seed 20
```

To replay one test from a source checkout, use its pytest node ID and the exact run seed recorded for that test. Set `--runs 1` so the supplied seed is used unchanged:

```shell
python flaky.py run tests/test_mod.py::test_case --runs 1 --seed 42 --db .flaky/results.sqlite3
```

Replace `42` with the run-level seed shown in the previous session's output or JSON (it may differ from that session's base seed). The replay is saved as a new session in the same SQLite database and produces the normal console/JSON output and HTML report.

Use `--python` to run pytest with the Python executable from the target project's environment, for example `flaky run tests/ --python .venv\Scripts\python.exe` on Windows. The default is the same interpreter running `flaky`.

The sample suite contains one stable test and one intentionally seed-sensitive test. It should produce a flaky classification over multiple runs.
`sample_report.html` is an example report generated from that sample suite.

Reproducibility is best-effort: use the same project, Python and pytest versions, dependencies, environment, and base seed. Reports record the pytest interpreter, Python and pytest versions, platform, and whether NumPy is installed. Python's `random` and optional NumPy `numpy.random` are seeded; other third-party random generators are not. The detector cannot eliminate nondeterminism caused by time, network services, concurrency, operating-system scheduling, or external state.

Options:

| Option | Default | Description |
|---|---|---|
| `--python PATH` | Current interpreter | Python executable used to run pytest |
| `--runs N` | `30` | Number of pytest executions; must be positive |
| `--min-observations N` | `2` | Minimum non-skipped observations required to classify a test as flaky |
| `--seed N` | Random | Reproducible base seed |
| `--db PATH` | `.flaky/results.sqlite3` | SQLite database for run history |
| `--report PATH` | `flaky-report.html` | Standalone HTML report |
| `--timeout SECONDS` | No timeout | Maximum time allowed for each pytest execution |
| `--json` | Off | Print per-run and per-test observations as JSON |
| `--fail-on flaky\|broken\|any` | Off | Exit with status 1 when the selected classification is found |

By default, finding flaky or broken tests remains informational and exits successfully. Use `--fail-on flaky` or `--fail-on any` in CI when detections should fail the job. Execution errors still exit with status 2. JSON is written to standard output; diagnostics are written to standard error.

```shell
# Machine-readable detail and a CI gate
flaky run tests/ --runs 30 --seed 20 --json --fail-on any

# Browse saved sessions, then recreate a report from one
flaky history --db .flaky/results.sqlite3
flaky report --db .flaky/results.sqlite3
flaky report SESSION_ID --db .flaky/results.sqlite3 --output prior-run.html
```

`flaky --version` prints the installed CLI version, and `flaky COMMAND --help` shows command-specific options.

Tests are classified from the non-skipped observations in the current detection session. A flaky result requires at least `--min-observations` combined passing and failing observations; below that threshold, a mixed pass/fail result is reported as **Insufficient data**. Stable and broken classifications retain their existing behavior:

- **Stable:** at least one pass and no failures.
- **Flaky:** at least one pass and one failure, with the configured minimum number of non-skipped observations.
- **Broken:** failures and no passes.
- **Not evaluated:** only skipped observations or no observations.
- **Insufficient data:** both passes and failures were observed, but fewer than the configured minimum.

Failure rate is `failed / (passed + failed)`; skipped tests are excluded. Reports show the pass/fail/skip counts, number of executed outcomes, completed runs observed/missing, observation status, failure rate, and comparison status. A skipped testcase is an observed outcome, not a missing run; runs marked incomplete due to execution, timeout, or invalid JUnit output are excluded from missing-run counts and classifications. The observation status distinguishes tests that are intermittently missing, consistently absent, intermittently skipped, or present in every completed run. Classification remains based on recorded pass/fail outcomes, while the separate status makes incomplete collection explicit instead of confusing it with full stability. If no test IDs were observed in a completed run, reports also show the number of such runs; tests known from the previous session but absent from every current completed run are listed as not evaluated and consistently absent. JSON retains partial test observations from incomplete runs for diagnosis and marks each with `"completed": false`; these observations are excluded from aggregate counts. Each report compares with the latest earlier completed session for the same suite path, identifying newly flaky, recovered, and consistently failing tests; a classification-history table also shows each observed test's classifications across all earlier completed sessions. The selected threshold is saved with each session, including for databases upgraded from the earlier schema. Captured pytest output is retained per run, including partial output from timeouts, and is available in JSON and expandable sections of the HTML report. Finding flaky or broken tests is a completed detection, so the command exits successfully. If pytest cannot execute, produces no usable JUnit output, or exceeds its timeout, the command reports the problem and exits nonzero. Results from completed runs remain in SQLite and an incomplete HTML report is written when possible.

## Database

The SQLite database is local to the selected `--db` path (by default `.flaky/results.sqlite3`) and records each detection session, each iteration's seed, pytest exit code and captured output, environment metadata, and each individual test result, duration, and message. Reports and database files stay on the machine unless you explicitly share them. Use a separate `--db` path when running concurrent detection processes against different suites.

## Development and CI

Implementation is separated by responsibility: `models.py` holds result models and classification, `junit.py` parses pytest XML, `storage.py` handles SQLite, and `execution.py` runs and reloads detections. `core.py` retains compatibility imports.

Run the unit tests with:

```shell
python -m pytest tests/ -q
```

The GitHub Actions workflow runs on pushes, pull requests, and manual dispatch with Python 3.11–3.14. It runs the unit tests, detects results in the sample suite, and uploads `flaky-report.html` as a workflow artifact. Add `--fail-on any` to a detection command in CI to make flaky or broken classifications fail the job; omit it to keep detection informational.
