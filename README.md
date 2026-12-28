# Flaky Test Detector

A Python 3 command-line tool that runs a pytest suite repeatedly, randomizes test order with a recorded seed on every run, stores JUnit outcomes in SQLite, and generates a standalone HTML report.

## Requirements

- Python 3.9 or newer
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

The command runs pytest in a fresh subprocess for every iteration. Each iteration gets a different seed, printed in the summary and persisted with its results. The seed randomizes collection order; the detector also seeds Python's `random` module separately for each test. Set `--seed` to make the sequence reproducible.

```shell
python flaky.py run sample_tests/ --runs 10 --seed 20
```

The sample suite contains one stable test and one intentionally seed-sensitive test. It should produce a flaky classification over multiple runs.
`sample_report.html` is an example report generated from that sample suite.

Options:

| Option | Default | Description |
|---|---|---|
| `--runs N` | `30` | Number of pytest executions; must be positive |
| `--seed N` | Random | Reproducible base seed |
| `--db PATH` | `.flaky/results.sqlite3` | SQLite database for run history |
| `--report PATH` | `flaky-report.html` | Standalone HTML report |
| `--timeout SECONDS` | No timeout | Maximum time allowed for each pytest execution |

Tests are classified from the non-skipped observations in the current detection session:

- **Stable:** at least one pass and no failures.
- **Flaky:** at least one pass and at least one failure.
- **Broken:** failures and no passes.
- **Not evaluated:** only skipped observations or no observations.

Failure rate is `failed / (passed + failed)`; skipped tests are excluded. Finding flaky or broken tests is a completed detection, so the command exits successfully. If pytest cannot execute, produces no usable JUnit output, or exceeds its timeout, the command reports the problem and exits nonzero. Results from completed runs remain in SQLite and an incomplete HTML report is written when possible.

## Database

The SQLite database records each detection session, each iteration's seed and pytest exit code, and each individual test result, duration, and message. Use a separate `--db` path when running concurrent detection processes against different suites.

## Development and CI

Run the unit tests with:

```shell
python -m pytest tests/ -q
```

The GitHub Actions workflow runs on pushes, pull requests, and manual dispatch. It runs the unit tests, detects results in the sample suite, and uploads `flaky-report.html` as a workflow artifact.
