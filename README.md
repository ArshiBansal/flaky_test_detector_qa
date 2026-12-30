# Flaky Test Detector

<img src="assets/flaky-test-detector-banner.svg" alt="Flaky Test Detector: repeat seeded pytest runs and find inconsistent outcomes. A terminal shows the command flaky run tests/ --runs 30 with a typewriter-style reveal. Uses pytest, seeded runs, SQLite, and an HTML report." width="100%">

A Python command-line tool that runs a pytest suite repeatedly with recorded seeds, saves JUnit outcomes in SQLite, compares sessions for the same suite, and generates a standalone HTML report.

> [!NOTE]
> A passing run does not prove a test is deterministic: ~~one pass is enough~~ the detector compares non-skipped outcomes across repeated runs.

---

### 🧭 Jump to a section

**Start here:** [At a glance](#at-a-glance) · [Quick start](#quick-start) · [Detection flow](#detection-flow) · [Run and replay](#run-and-replay)

**Reference:** [CLI options](#cli-options) · [Exit codes and files](#exit-codes-and-saved-files) · [Understand the results](#understand-the-results) · [Database and reports](#database-and-reports)

**More:** [Workflow tips](#workflow-tips-and-troubleshooting) · [Development and CI](#development-and-ci) · [License](#license) · [The case continues](#the-case-continues)

<a id="at-a-glance"></a>
## At a glance 🧭

- **Python:** 3.11 or newer
- **pytest:** 7.0 or newer
- **Install:** `python -m pip install .`
- **Outputs:** local SQLite history and a standalone HTML report; optionally, structured JSON
- **Scope:** local pytest detection, not a hosted dashboard, machine-learning service, parallel runner, or alerting system

<a id="quick-start"></a>
## Quick start 🚀

Install the project and its declared runtime dependency in your environment:

```shell
python -m pip install .
```

Run a suite from a source checkout:

```shell
python flaky.py run tests/ --runs 30
```

Or, after installation:

```shell
flaky run tests/ --runs 30
```

Each iteration starts pytest in a fresh subprocess. Seeds are recorded with the results; `--seed` sets the base seed, and each run increments it by one. Test collection order is randomized, and Python's `random` module and, when installed, NumPy's `numpy.random` are seeded separately for each test.

```shell
# Reproduce a seed sequence and write structured output
flaky run tests/ --runs 30 --seed 20 --json
```

<a id="detection-flow"></a>
## Detection flow 🔄

```mermaid
flowchart LR
    A["Pytest suite"] --> B["Fresh pytest subprocess<br/>per iteration"]
    B --> C["Seeded order<br/>and test execution"]
    C --> D["JUnit outcomes<br/>and captured output"]
    D --> E["SQLite session<br/>and run history"]
    E --> F{"Classify each test"}
    E --> G["Compare with earlier<br/>sessions for this suite"]
    F --> H["Standalone HTML report"]
    F --> I["Optional JSON output"]
    G --> H

    classDef suite fill:#e0e7ff,stroke:#4f46e5,color:#312e81
    classDef run fill:#dbeafe,stroke:#2563eb,color:#1e3a8a
    classDef store fill:#ccfbf1,stroke:#0f766e,color:#134e4a
    classDef result fill:#dcfce7,stroke:#16a34a,color:#14532d
    class A suite
    class B,C run
    class D,E,G store
    class F,H,I result
```

<a id="run-and-replay"></a>
## Run and replay 🎲

Set `--seed` to make the run-level seed sequence repeatable:

```shell
flaky run tests/ --runs 10 --seed 20
```

To replay one test from a source checkout, use its pytest node ID and the exact **run-level seed** recorded for that test. Set `--runs 1` so the supplied seed is used unchanged:

```shell
python flaky.py run tests/test_mod.py::test_case --runs 1 --seed 42 --db .flaky/results.sqlite3
```

Replace `42` with the run-level seed shown in the previous session's output or JSON; it can differ from that session's base seed. The replay is saved as a new session in the same SQLite database and produces the normal console or JSON output and HTML report.

Use `--python` to run pytest with the target project's Python executable, for example on Windows:

```shell
flaky run tests/ --python .venv\Scripts\python.exe
```

The default is the same interpreter running `flaky`. Pytest runs from the nearest project directory containing or above the suite (identified by a pytest or project marker), or from the suite directory if no marker is found. This keeps relative test-data paths independent of the directory used to invoke an absolute suite path.

<a id="cli-options"></a>
## CLI options ⚙️

| Option | Default | Description |
|---|---|---|
| `--python PATH` | Current interpreter | Python executable used to run pytest |
| `--runs N` | `30` | Number of pytest executions; must be positive |
| `--min-observations N` | `2` | Minimum non-skipped observations required to classify a test as flaky |
| `--seed N` | Random | Base seed; each run increments it by one |
| `--db PATH` | `.flaky/results.sqlite3` | SQLite database for detection history |
| `--report PATH` | `flaky-report.html` | Standalone HTML report path |
| `--timeout SECONDS` | No timeout | Maximum time allowed for each pytest execution |
| `--json` | Off | Print per-run and per-test observations as JSON |
| `--fail-on flaky\|broken\|any` | Off | Exit with status 1 when the selected classification is found |

Finding flaky or broken tests is informational by default and exits successfully. Use `--fail-on flaky` or `--fail-on any` in CI to fail the job for those classifications; use `--fail-on broken` to fail only for broken tests. Execution errors exit with status 2. JSON goes to standard output; diagnostics go to standard error.

Other commands:

```shell
# List saved sessions
flaky history --db .flaky/results.sqlite3

# Generate a report from the latest session, or specify a session ID
flaky report --db .flaky/results.sqlite3
flaky report SESSION_ID --db .flaky/results.sqlite3 --output prior-run.html
```

Run `flaky --version` for the installed version or `flaky COMMAND --help` for command-specific help.

<a id="exit-codes-and-saved-files"></a>
## Exit codes and saved files 📦

| Exit code | Meaning |
|---|---|
| `0` | The command completed. Pytest test failures are recorded as results; they do not by themselves mean detection failed. |
| `1` | A `run` completed and found a classification selected by `--fail-on`. |
| `2` | The command could not complete because of invalid input, an I/O or database error, or a pytest execution/JUnit/timeout error. |

| Artifact | Default | Notes |
|---|---|---|
| SQLite history | `.flaky/results.sqlite3` | Use the same `--db` path with `run`, `history`, and `report` to access the same sessions. |
| HTML report | `flaky-report.html` | Written by `run`; `--report` selects another path. `flaky report --output PATH` recreates a report from a saved session. |
| JSON output | Standard output | `run --json` still writes the HTML report. Redirect standard output to save JSON; diagnostics remain on standard error. |

<a id="understand-the-results"></a>
## Understand the results 🔍

Classification uses non-skipped pass/fail observations in the current detection session. A flaky result requires at least `--min-observations` such observations; the default is `2`.

| Classification | Meaning |
|---|---|
| **Stable** | At least one pass and no failures |
| **Flaky** | At least one pass and one failure, with the configured minimum number of non-skipped observations |
| **Broken** | Failures and no passes |
| **Not evaluated** | Only skipped observations or no observations |
| **Insufficient data** | Both passes and failures, but fewer than the configured minimum non-skipped observations |

Failure rate is `failed / (passed + failed)`; skipped tests are excluded. Reports include pass, fail, and skip counts; executed outcomes; completed runs observed or missing; observation status; failure rate; and comparison status.

A skipped testcase is an observed outcome, not a missing run. Runs incomplete because of execution errors, timeouts, or invalid JUnit output are excluded from missing-run counts and classifications. The observation status distinguishes intermittently missing tests, consistently absent tests, intermittently skipped tests, and tests present in every completed run. Classification uses recorded pass/fail outcomes; observation status makes incomplete collection visible separately.

If a completed run contains no test IDs, reports also show how many such runs occurred. Tests known from the previous session but absent from every current completed run are listed as not evaluated and consistently absent. JSON retains partial test observations from incomplete runs for diagnosis, marks them with `"completed": false`, and excludes them from aggregate counts.

Each report compares the current session with the latest earlier completed session for the same suite path, identifying newly flaky, recovered, and consistently failing tests. A classification-history table also shows each observed test's classifications across earlier completed sessions. The selected minimum-observation threshold is saved with each session, including in databases upgraded from the earlier schema.

Captured pytest output is retained per run, including partial output from timeouts, and is available in JSON and expandable sections of the HTML report.

> [!IMPORTANT]
> Reproducibility is *best-effort*. For the closest replay, keep the <u>project, Python and pytest versions, dependencies, environment, and base seed</u> the same. The detector does not seed third-party random generators other than optional NumPy `numpy.random`, and cannot eliminate nondeterminism from time, network services, concurrency, operating-system scheduling, or external state.

<a id="database-and-reports"></a>
## Database and reports 🗃️

The SQLite database is local to the selected `--db` path (by default `.flaky/results.sqlite3`). It records detection sessions, each iteration's seed and pytest exit code, captured output, environment metadata, and individual test results, durations, and messages. Reports and database files remain on the machine unless you explicitly share them. Use a separate `--db` path for concurrent detection processes against different suites.

`sample_tests/` contains one stable test and one intentionally seed-sensitive test; running it multiple times should produce a flaky classification. `sample_report.html` is an example report generated from that suite.

<a id="workflow-tips-and-troubleshooting"></a>
## Workflow tips and troubleshooting 🛠️

- **Trying to expose a rare flake?** Increase `--runs`; a finite session can miss intermittent failures. Check observation status as well as classification so skipped or missing tests aren't mistaken for stable results.
- **Detection stops before all runs finish?** Check the console diagnostic and the HTML report's run details and captured pytest output. If you set `--timeout`, confirm it allows enough time for each pytest execution.
- **History or report can't find a session?** Use the same `--db` path that was used for `run`; otherwise the command reads a different local database.

<a id="development-and-ci"></a>
## Development and CI 🧰

Implementation is separated by responsibility: `models.py` holds result models and classification, `junit.py` parses pytest XML, `storage.py` handles SQLite, and `execution.py` runs and reloads detections. `core.py` retains compatibility imports.

Run the unit tests:

```shell
python -m pytest tests/ -q
```

The GitHub Actions workflow runs on pushes, pull requests, and manual dispatch with Python 3.11–3.14. It runs the unit tests, detects results in the sample suite, and uploads `flaky-report.html` as a workflow artifact. Add `--fail-on any` to a detection command in CI to fail the job when flaky or broken tests are found; omit it to keep detection informational.

<a id="license"></a>
## License 📜

This project is distributed under the [MIT License](LICENSE).

---

<a id="the-case-continues"></a>
## The case continues 🐛🔎

<img src="assets/test-detective-mascot.svg" alt="A friendly teal beetle test detective in a slate cap inspects a green checkmark through a blue magnifying glass." width="180">

Every test leaves clues. Follow the seed, compare the runs, and let the next report tell you what changed.
