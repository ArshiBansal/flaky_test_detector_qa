<img src="assets/flaky-test-detector-banner.svg" alt="Flaky Test Detector: repeat seeded pytest runs and find inconsistent outcomes. A terminal shows the command flaky run tests/ --runs 30 with a typewriter-style reveal. Uses pytest, seeded runs, SQLite, and an HTML report." width="100%">

A Python command-line tool that gives pytest repeated, seeded runs, saves JUnit outcomes in SQLite, compares sessions for the same suite, and creates a standalone HTML report. When a test's behavior changes from run to run, the report helps you follow the clues.

> [!NOTE]
> One green run is a clue, not a verdict: ~~one pass is enough~~ the detector compares non-skipped outcomes across repeated runs.

### 🧭 Jump to a section

**Start here:** [At a glance](#at-a-glance) · [Quick start](#quick-start) · [Detection flow](#detection-flow) · [Run and replay](#run-and-replay)

**Reference:** [CLI options](#cli-options) · [Exit codes and files](#exit-codes-and-saved-files) · [Understand the results](#understand-the-results) · [Database and reports](#database-and-reports)

**More:** [Workflow tips](#workflow-tips-and-troubleshooting) · [Development and CI](#development-and-ci) · [License](#license)

<h2 id="at-a-glance"><img src="assets/section-headings/at-a-glance.svg" alt="At a glance. A local, repeatable pytest workflow." width="760" height="72"></h2>

- **Python:** 3.11 or newer
- **pytest:** 7.0 or newer
- **Install:** `python -m pip install .`
- **Outputs:** local SQLite history and a standalone HTML report; optionally, structured JSON
- **Scope:** local pytest detection, not a hosted dashboard, machine-learning service, parallel runner, or alerting system

<h2 id="quick-start"><img src="assets/section-headings/quick-start.svg" alt="Quick start. Install once, then run detection against your suite." width="760" height="72"></h2>

Install the project and its declared runtime dependency in the environment where you plan to run detection:

*One install, then you're on the trail: `python -m pip install .`*

From a source checkout, give the sample suite ten chances to show its seed-sensitive side:

*`python flaky.py run sample_tests/ --runs 10`*

After installation, the same investigation starts with:

*`flaky run sample_tests/ --runs 10`*

Every iteration starts pytest in a fresh subprocess: a new run, a new clue. Seeds are saved with the results; `--seed` sets the starting seed, and each run increments it by one. Test collection order is randomized, and Python's `random` module and, when installed, NumPy's `numpy.random` are seeded separately for each test.

*Repeat this seed sequence; JSON goes to stdout and the HTML report is still saved: `flaky run sample_tests/ --runs 10 --seed 20 --json`*

<h2 id="detection-flow"><img src="assets/section-headings/detection-flow.svg" alt="Detection flow. From a seeded pytest run to a saved report." width="760" height="72"></h2>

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

<h2 id="run-and-replay"><img src="assets/section-headings/run-and-replay.svg" alt="Run and replay. Follow a recorded seed back to one test." width="760" height="72"></h2>

Want to retrace a whole run sequence? Give it a base seed:

*`flaky run sample_tests/ --runs 10 --seed 20`*

To replay one test from a source checkout, use its pytest node ID and the exact **run-level seed** recorded for that test. Set `--runs 1` so the supplied seed is used unchanged:

*Replace `42` with the run-level seed recorded for this test: `python flaky.py run sample_tests/test_sample_suite.py::test_seed_sensitive_example --runs 1 --seed 42 --db .flaky/results.sqlite3`*

Use the run-level seed shown in the previous session's output or JSON; it can differ from that session's base seed. The replay becomes a new session in the same SQLite database and produces the usual console or JSON output and HTML report.

If your suite lives in another environment, point `--python` at that environment's interpreter (with pytest and the suite's dependencies installed). For example, on Windows:

*On Windows: `flaky run tests/ --python .venv\Scripts\python.exe`*

The HTML report includes the focused failure message and traceback, run number, seed, and a replay command for each failed observation. Pytest's exact node ID is persisted, so replay targets the recorded parameter case as well as the test function. Detection records the interpreter and working directory used for pytest so the replay uses the same values. Existing database rows predate exact node IDs, so replay commands are available for newly recorded observations. By default, pytest runs from the nearest project directory containing or above the suite (identified by a pytest or project marker), or from the suite directory if no marker is found. Override it with `--cwd PATH`; this also keeps relative test-data paths on the right trail when passing an absolute suite path.

<h2 id="cli-options"><img src="assets/section-headings/cli-options.svg" alt="CLI options. Tune runs, reports, and CI behavior." width="760" height="72"></h2>

| Option | Default | Description |
|---|---|---|
| **`--python PATH`** | *Current interpreter* | Python executable used to run pytest |
| **`--cwd PATH`** | *Nearest project directory* | Working directory used for each pytest execution |
| **`--runs N`** | `30` | *Positive* number of pytest executions |
| **`--min-observations N`** | `2` | Minimum *non-skipped* observations required for a flaky classification |
| **`--seed N`** | *Random* | Starting seed; *each run* increments it by one |
| **`--db PATH`** | `.flaky/results.sqlite3` | SQLite database for session history |
| **`--report PATH`** | `flaky-report.html` | Destination for the standalone HTML report |
| **`--timeout SECONDS`** | *No timeout* | Maximum time allowed *per pytest execution* |
| **`--json`** | *Off* | Print per-run and per-test observations as JSON |
| **`--fail-on flaky\|broken\|any`** | *Off* | Exit with status `1` when the selected classification is found |

By default, flaky and broken tests are findings, not command failures. Raise the flag in CI with `--fail-on flaky` or `--fail-on any`; choose `--fail-on broken` to gate only on broken tests. Execution errors exit with status 2. JSON goes to standard output; diagnostics go to standard error.

Pass standard pytest options after `--`. They are forwarded to each pytest execution, while detector options remain separate:

*`flaky run tests/ --runs 10 -- -m slow -k database --maxfail=1`*

For example, `-m` selects tests by marker, `-k` selects by keyword, and `--maxfail` controls pytest's failure limit.

Other commands:

- *See recent sessions: `flaky history --db .flaky/results.sqlite3`*
- *Refresh the latest report: `flaky report --db .flaky/results.sqlite3`*
- *Inspect a session: `flaky report SESSION_ID --db .flaky/results.sqlite3 --output prior-run.html`*

Use `flaky --version` to check the installed version, or `flaky COMMAND --help` when a command's options need a closer look.

<h2 id="exit-codes-and-saved-files"><img src="assets/section-headings/exit-codes-and-saved-files.svg" alt="Exit codes and saved files. Know what each command returns and writes." width="760" height="72"></h2>

| Exit code | Meaning |
|---|---|
| **`0`** | Command completed. Test failures are recorded as results; *by themselves*, they do not mean detection failed. |
| **`1`** | `run` completed and found a classification selected by `--fail-on`. |
| **`2`** | Invalid input, I/O or database error, or pytest execution, JUnit, or timeout error. |

| Artifact | Default or destination | Details |
|---|---|---|
| **SQLite history** | `.flaky/results.sqlite3` | Use the same `--db` path with `run`, `history`, and `report` to access the same sessions. |
| **HTML report** | `flaky-report.html` | *Written by `run`.* Select another path with `--report`; `flaky report --output PATH` rebuilds it from a saved session. |
| **JSON output** | *Standard output* | `run --json` still writes the HTML report. Redirect standard output to save JSON; diagnostics go to standard error. |

<h2 id="understand-the-results"><img src="assets/section-headings/understand-the-results.svg" alt="Understand the results. Separate flaky outcomes from skips and missing tests." width="760" height="72"></h2>

For each test, the detector checks non-skipped pass/fail observations in the current session. A test is **Flaky** when it both passes and fails and meets `--min-observations` (default: `2`).

| Classification | Meaning |
|---|---|
| **Stable** | At least one pass and *no failures* |
| **Flaky** | At least one pass and one failure, with the configured minimum *non-skipped observations* |
| **Broken** | Failures and *no passes* |
| **Not evaluated** | *Only* skipped observations or no observations |
| **Insufficient data** | Both passes and failures, but *fewer than the configured minimum* non-skipped observations |

<figure>
  <img src="assets/classification-code-card.svg" alt="CodeSnap-inspired Python code card showing that skipped outcomes are excluded from executed and failure rate, and a test is flaky when it has both passes and failures and meets the minimum observations." width="100%">
  <figcaption><em>Code transcription: <code># Skipped outcomes are excluded from executed and failure_rate.</code><br><code>executed = passed + failed</code><br><code>failure_rate = failed / executed if executed else 0.0</code><br><code>flaky = passed &gt; 0 and failed &gt; 0 and executed &gt;= min_observations</code></em></figcaption>
</figure>

Think of the classification as the verdict and observation status as the collection notes: both matter, and they answer different questions.

- **Failure rate and report fields:** `failed / (passed + failed)`; skipped tests are excluded. Reports show pass/fail/skip counts, executed outcomes, completed runs observed or missing, observation status, failure rate, and comparison status.
  > *pass/fail counts → failure rate; skipped outcomes → excluded*
- **Skipped, missing, and incomplete runs:** A skip is an observation; a missing test was absent from a completed run. Runs incomplete because of execution errors, timeouts, or invalid JUnit are excluded from missing-run counts and classifications. Observation status distinguishes intermittently missing tests, consistently absent tests, intermittently skipped tests, tests skipped in every completed run, and tests present in every completed run.
  > *skip → observed; missing → absent from completed run; incomplete → excluded from classification and missing-run counts*
- **Empty runs, absent tests, and JSON:** Reports count completed runs with no test IDs. A test known from the previous session but absent from every current completed run is listed as not evaluated and consistently absent. JSON retains partial observations from incomplete runs with `"completed": false` for diagnosis, but excludes them from aggregate counts.
  > *empty completed run → counted; partial JSON → diagnosis, not aggregate counts*
- **Session history and threshold:** Reports compare with the latest earlier completed session for the same suite path and identify newly flaky, recovered, and consistently failing tests. Classification history spans earlier completed sessions; each session also saves its minimum-observation threshold, including in databases upgraded from the earlier schema.
  > *same suite path → prior completed session → classification trend*
- **Captured pytest output:** Output is kept per run and shown in JSON and expandable HTML sections, including partial output from timeouts. Even a run that times out can leave a useful clue.
  > *pytest output + run seed → report details → replay the suspect*

> [!IMPORTANT]
> Reproducibility is *best-effort*, not a crystal ball. For the closest replay, keep the <u>project, Python and pytest versions, dependencies, environment, and base seed</u> the same. The detector seeds Python's `random` and optional NumPy `numpy.random`; other third-party random generators are not seeded. Time, network services, concurrency, operating-system scheduling, and external state can still add surprises.

<h2 id="database-and-reports"><img src="assets/section-headings/database-and-reports.svg" alt="Database and reports. Keep session history and portable HTML reports." width="760" height="72"></h2>

Repeated pytest runs save outcomes, seeds, and environment details in SQLite; saved records power session history, standalone HTML reports, optional JSON output, and dependency comparisons with the latest prior completed session.

```mermaid
flowchart LR
    A["flaky run"] --> B["SQLite database<br/>selected with --db<br/>default: .flaky/results.sqlite3"]
    B --> C["Sessions and runs<br/>seeds, pytest exit codes,<br/>captured output and environment"]
    B --> D["Test results<br/>outcomes, durations, messages<br/>and exact pytest node IDs"]
    B --> E["Dependency environment<br/>sorted installed-package manifest<br/>and SHA-256 fingerprint"]
    E --> F{"Compare with latest prior<br/>completed session for this suite"}
    F --> G["Show added, removed and<br/>version-changed packages<br/>as investigation clues, not proof"]
    F -. "older session has no manifest" .-> H["Comparison unavailable"]
    B --> I["flaky history<br/>list saved sessions"]
    B --> J["flaky report<br/>rebuild report from saved data"]
    C --> J
    D --> J
    E --> J
    J --> K["Standalone HTML report"]
    A --> K
    A --> L["Optional JSON<br/>printed to stdout"]

    M["Keep database and reports local<br/>unless you choose to share them"] -.- B
    N["Use a separate --db path<br/>for concurrent detections"] -.- B
    O["sample_tests/<br/>stable and seed-sensitive examples"] -.-> A
    P["sample_report.html<br/>example report"] -.-> K

    classDef run fill:#dbeafe,stroke:#2563eb,color:#1e3a8a
    classDef store fill:#ccfbf1,stroke:#0f766e,color:#134e4a
    classDef result fill:#dcfce7,stroke:#16a34a,color:#14532d
    classDef note fill:#fff8c5,stroke:#d4a72c,color:#633c01
    class A run
    class B,C,D,E,F,I,J store
    class G,H,K,L result
    class M,N,O,P note
```

<h2 id="workflow-tips-and-troubleshooting"><img src="assets/section-headings/workflow-tips-and-troubleshooting.svg" alt="Workflow tips and troubleshooting. Practical checks for common investigation blockers." width="760" height="72"></h2>

- **Is a rare flake playing hide-and-seek?** Increase `--runs`; a finite session can miss intermittent failures. Check observation status as well as classification so skipped or missing tests aren't mistaken for stable results.
- **Did detection stop early?** Check the console diagnostic and the HTML report's run details and captured pytest output. If you set `--timeout`, make sure each pytest run has enough time to finish.
- **Can't find a session in history or a report?** Use the same `--db` path as `run`; otherwise you're checking a different local database.

<h2 id="development-and-ci"><img src="assets/section-headings/development-and-ci.svg" alt="Development and CI. Test locally and keep reports as workflow artifacts." width="760" height="72"></h2>

The code has a few focused jobs: `models.py` holds result models and classification, `junit.py` parses pytest XML, `storage.py` handles SQLite, and `execution.py` runs and reloads detections. `core.py` keeps compatibility imports around.

Give the unit tests a turn:

*Check the detector itself before sending it to CI: `python -m pytest tests/ -q`*

The GitHub Actions workflow runs on pushes, pull requests, and manual dispatch with Python 3.11–3.14. It runs the unit tests, checks the sample suite, and uploads `flaky-report.html` as a workflow artifact. Add `--fail-on any` to a detection command in CI to fail the job when flaky or broken tests are found; leave it out to keep findings informational.

<h2 id="license"><img src="assets/section-headings/license.svg" alt="License. MIT licensed with clear terms for reuse." width="760" height="72"></h2>

This project is distributed under the [MIT License](LICENSE).

> [!TIP]
> 🔎 **Next clue:** Run it, note the seed, replay the suspect. The seed is your breadcrumb back to the test. [Start with Quick start →](#quick-start)
