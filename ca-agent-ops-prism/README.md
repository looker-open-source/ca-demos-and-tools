<!--
Copyright 2026 Google LLC

Licensed under the Apache License, Version 2.0 (the "License");
you may not use this file except in compliance with the License.
You may obtain a copy of the License at

     http://www.apache.org/licenses/LICENSE-2.0

Unless required by applicable law or agreed to in writing, software
distributed under the License is distributed on an "AS IS" BASIS,
WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
See the License for the specific language governing permissions and
limitations under the License.
-->

# Prism

> [!WARNING]
> **Prism has moved to [`GoogleCloudPlatform/conversational-analytics-prism`](https://github.com/GoogleCloudPlatform/conversational-analytics-prism).**
> This `ca-agent-ops-prism/` directory is deprecated and mirrored temporarily so existing links keep working. Use [`GoogleCloudPlatform/conversational-analytics-prism`](https://github.com/GoogleCloudPlatform/conversational-analytics-prism) for new clones, issues, and pull requests.

**This is not an officially supported Google product. Eligibility for the
[Google Open Source Software Vulnerability Rewards Program](https://bughunters.google.com/open-source-security)
is determined by the
[Google Open Source Software Vulnerability Reward Program Rules](https://bughunters.google.com/about/rules/open-source/google-open-source-software-vulnerability-reward-program-rules).**

Prism is a standalone Python application for evaluating Conversational Analytics
(Gemini Data Analytics) agents. You define test suites of questions and
assertions, run them against an agent, inspect execution traces in the web UI,
and optionally stream completed runs to BigQuery for long-term analysis.

Prism uses a Dash web UI, PostgreSQL for application state, and an in-process
background worker pool for evaluation runs and scheduled jobs.

## Quick Start

### Prerequisites

-   [uv](https://astral.sh/uv) (installs Python 3.13+ and project dependencies
    automatically)
-   Docker (recommended for running PostgreSQL locally) or a local PostgreSQL
    installation
-   Google Cloud SDK (`gcloud`) for Application Default Credentials
-   A Google Cloud project with these APIs enabled:
    -   Gemini Data Analytics API (`geminidataanalytics.googleapis.com`)
    -   Vertex AI API (`aiplatform.googleapis.com`)
    -   BigQuery API (`bigquery.googleapis.com`), if your agents query BigQuery
        tables or you enable BigQuery export

### 1. Create `.env` and Authenticate

Copy `.env.example` to `.env` before running the database setup script:

```bash
cp .env.example .env
```

Set `PRISM_GDA_PROJECTS` and `PRISM_GENAI_CLIENT_PROJECT` in `.env`. The
database setup script only overwrites `DATABASE_URL` and `TEST_DATABASE_URL` and
leaves your other settings alone.

> [!WARNING]
>
> If `PRISM_GDA_PROJECTS` is unset, the app still starts, but the project
> dropdown on `/agents/onboard/new` and `/agents/onboard/existing` is empty with
> no error message. You cannot create or onboard agents until it is set.

Authenticate with Google Cloud Application Default Credentials:

```bash
gcloud auth application-default login
```

### 2. Set Up PostgreSQL

Set `DB_PASS` in your shell and run the database setup script:

```bash
DB_PASS=your-local-password ./scripts/setup_postgres.sh
```

By default, this starts a `postgres:17` Docker container (`postgres_local`) on
`127.0.0.1:5432` (override with `DB_PORT`) and creates the `prism` and
`prism_test` databases. It then backs up any existing `.env` to `.env.bak`,
updates `DATABASE_URL` and `TEST_DATABASE_URL`, and runs
`uv run alembic upgrade head`.

Database files live in the named Docker volume `postgres_local_data`, so
recreating the container (for example, after changing `DB_PORT`) preserves your
data. If an older `postgres_local` container exists without that volume, the
script warns you and prompts before removing it.

> [!IMPORTANT]
>
> If `DB_PASS` is unset in Docker mode, the script falls back to
> `CHANGEME-local-only`. Never use this fallback password on a database
> reachable over a network.
>
> With `--no-docker`, `DB_PASS` defaults to empty and the PostgreSQL role is
> created without a password (relying on local trust authentication). Set
> `DB_PASS` if you want password authentication on a host PostgreSQL instance.

Supported flags for `./scripts/setup_postgres.sh`:

-   `--no-docker`: Use a host PostgreSQL installation instead of Docker. On
    Linux this runs superuser commands through `sudo -u postgres psql`, so you
    need sudo access and a `postgres` system user. On macOS it connects as your
    current user over `psql`'s default local socket and writes `?host=/tmp` into
    `.env`.
-   `--sudo`: Prefix `docker` commands with `sudo` if your user cannot access
    the Docker daemon directly.
-   `--nuke`: Drop and recreate the `prism` and `prism_test` databases. The
    script always prompts for confirmation before dropping them.

### 3. Run the App

Start the local Flask development server:

```bash
./scripts/run_app.sh
```

Or invoke it directly:

```bash
uv run python src/prism/ui/app.py
```

Open `http://127.0.0.1:8080` in your browser (override the bind address and port
with `PRISM_HOST` and `PORT`). Setting `PRISM_DEBUG=true` enables the Werkzeug
debugger and auto-reloader. Leave it off outside local development because the
debugger allows arbitrary Python execution.

To run locally with Gunicorn instead of the Flask development server:

```bash
./scripts/run_prod.sh
```

This runs Gunicorn with 1 worker and 8 threads on `0.0.0.0:${PORT:-8080}` with
`--timeout ${TIMEOUT:-3600}`. Keep `--workers 1`. Importing `prism.prod` starts
the in-process background worker pool, so multiple Gunicorn processes would run
competing pools against the same queue.

## How Evaluations Run

The worker pool runs one evaluation at a time across the entire app. It picks
the oldest `PENDING` run, marks it `RUNNING`, and executes trials in parallel
subprocesses up to the run's `concurrency` limit (default `2`, max `16`).

While any run is `RUNNING` or `PAUSED`, other `PENDING` runs wait in the queue.
Pausing a run holds the active slot until you resume or cancel it. The UI does
not show queue positions for waiting runs.

A second background thread checks cron schedules every 15 seconds and queues due
evaluations as `PENDING` runs. You can also queue due schedules from the command
line (it inserts `PENDING` runs and exits without starting the worker pool):

```bash
uv run python -m prism.cli trigger-schedules [--limit 20] [--run-migrations]
```

## Configuration

Prism reads configuration from environment variables and loads `.env` from the
repository root if present (`python-dotenv` in Python, and `scripts/dotenv.sh`
in the shell wrappers without shell expansion). Already-exported shell variables
always take precedence. `./scripts/setup_postgres.sh` ignores `.env` while
setting up PostgreSQL (though its final `uv run alembic upgrade head` step reads
`.env`), and `scripts/check_cloud_sql_connection.py` reads only shell variables.
See `.env.example` for the full list.

### Database

Prism resolves the database connection (`settings.final_database_url`) in this
order: `INSTANCE_CONNECTION_NAME`, then `DATABASE_URL`, then the local fallback
`postgresql://localhost/prism`.

-   `INSTANCE_CONNECTION_NAME`: Cloud SQL instance connection name
    (`project:region:instance`). Connects through the Cloud SQL Python
    Connector.
-   `DATABASE_URL`: PostgreSQL connection URI, used when
    `INSTANCE_CONNECTION_NAME` is unset.
-   `DB_USER`, `DB_PASS`, `DB_NAME`: Used by the Cloud SQL connector path (with
    `INSTANCE_CONNECTION_NAME`) and read from the shell environment by
    `./scripts/setup_postgres.sh`. `DB_NAME` defaults to `prism`. `DB_PASS`
    defaults to empty in the app and under `--no-docker`, and to
    `CHANGEME-local-only` in Docker mode. `DB_USER` defaults to `postgres` in
    `src/prism/server/config.py` and to `$(whoami)` in `setup_postgres.sh`;
    export `DB_USER` before running the setup script if you want them to match.
-   `DB_IP_TYPE`: `PUBLIC` (default) or `PRIVATE`, passed to the Cloud SQL
    Python Connector. Set to `PRIVATE` for instances without a public IP.
-   `DB_PORT` (default `5432`): Read only by `./scripts/setup_postgres.sh` from
    the shell environment. Sets the host-side port for Docker
    (`127.0.0.1:$DB_PORT`) or the host PostgreSQL port under `--no-docker`.
-   `DB_HOST`: Read only by `./scripts/setup_postgres.sh` from the shell
    environment. Sets the host written into `.env` and passed to `psql` for
    connection verification. Defaults to `localhost` in Docker mode; under
    `--no-docker` it has no default (honored if exported, otherwise `.env` uses
    a Unix socket `?host=` parameter). Newly created Docker containers always
    bind to `127.0.0.1` (existing containers are reused with a warning if bound
    to all interfaces).
-   `TEST_DATABASE_URL`: Database URI used by `./scripts/run_tests.sh` (see
    [Unit and Integration Tests](#unit-and-integration-tests)).
-   `E2E_DATABASE_URL`: Optional database URI for `./scripts/run_e2e.sh`. If
    unset, the script derives an `*_e2e` database name from `TEST_DATABASE_URL`
    (see [Browser End-to-End Tests](#browser-end-to-end-tests)).

### Server

-   `PRISM_HOST` (default `127.0.0.1`) and `PORT` (default `8080`): Bind address
    and port for `src/prism/ui/app.py`. `./scripts/run_prod.sh` and `Dockerfile`
    also read `PORT` and bind Gunicorn to `0.0.0.0:$PORT`.
-   `TIMEOUT` (default `3600`): Gunicorn `--timeout` in seconds, read only by
    `./scripts/run_prod.sh`.
-   `PRISM_DEBUG` (default `false`): Enables the Werkzeug debugger and
    auto-reloader in `src/prism/ui/app.py` (local development only).

### Google Cloud Projects and Agent Locations

-   `PRISM_GDA_PROJECTS`: Comma-separated Google Cloud project IDs containing
    Conversational Analytics agents (for example, `project-1,project-2`). No
    default; required to create or discover agents in the UI.
-   `PRISM_GDA_LOCATIONS`: Comma-separated Google Cloud locations to scan during
    agent discovery, or `-` for an aggregated listing on the global endpoint.
    Defaults to `global,us,eu`.
-   `PRISM_GENAI_CLIENT_PROJECT`: Google Cloud project billed for Vertex AI Gen
    AI evaluation calls.
-   `PRISM_GENAI_CLIENT_LOCATION`: Location for Vertex AI Gen AI evaluation
    calls. Defaults to `global`.

How Prism handles agent locations:

-   **Storage and creation**: Each onboarded agent stores its location
    (`global`, `us`, `eu`, or a specific region) and embeds it in resource paths
    (`projects/{project}/locations/{location}/...`). Agents created through
    `/agents/onboard/new` use `global`.
-   **Discovery**: Scans all locations in `PRISM_GDA_LOCATIONS` concurrently, so
    there is no region picker in the UI.
-   **Endpoint routing**: Chat requests (`DataChatServiceClient`) always use the
    global endpoint (`geminidataanalytics.googleapis.com`). Global agent reads
    call `geminidataanalytics.googleapis.com` directly. Regional agent reads
    (`DataAgentServiceClient`) query `locations/-` on the global endpoint first
    and fall back to `geminidataanalytics.{location}.rep.googleapis.com`.
    Regional writes (`create_agent` and `update_agent`) call the regional
    endpoint directly.

### Agent Authentication

-   **Looker agents**: Require a Looker Instance URI, Client ID, and Client
    Secret.
-   **BigQuery agents**: Authenticate with Application Default Credentials (see
    [IAM Roles](#iam-roles)) and require read access to the datasets queried by
    the agent.

## BigQuery Export

BigQuery export is optional. It copies completed runs to BigQuery so you can
query them with SQL or build dashboards. PostgreSQL handles application state,
worker locks, and most UI queries (the evaluation detail page queries BigQuery
for the export status badge on completed runs).

| Variable | Description | Default |
| :--- | :--- | :--- |
| `BIGQUERY_EXPORT_ENABLED` | Enables asynchronous streaming of completed evaluation runs to BigQuery. | `false` |
| `BIGQUERY_EXPORT_PROJECT` | Target Google Cloud project ID for the BigQuery dataset. | (unset) |
| `BIGQUERY_EXPORT_DATASET` | Target BigQuery dataset ID. | `prism_evals` |
| `BIGQUERY_EXPORT_LOCATION` | BigQuery location used when creating the dataset. | `US` |

### Export Behavior and Tables

-   **Asynchronous streaming**: When the final trial in a run finishes and
    export is enabled, the worker starts a background thread
    (`BigQueryExporter.export_run_async()`) to stream the run data to BigQuery.
-   **Tables**:
    -   `prism_eval_runs` (day-partitioned on `created_at`): Run metadata, agent
        context snapshot, aggregate accuracy, `scored_trials`, `total_trials`,
        duration, and status.
    -   `prism_eval_trials` (day-partitioned on `created_at`): Questions,
        responses, scores, duration, time to first response (TTFR), retry
        counts, and errors.
    -   `prism_eval_assertion_results` (ingestion-time day-partitioned):
        Per-assertion outcomes, scores, weights, and reasoning.
    -   `prism_eval_traces` (ingestion-time day-partitioned): Execution trace
        steps, tool timestamps, and serialized JSON event payloads.
-   **Deduplication**: `is_run_exported(run_id)` checks BigQuery before
    exporting, and an in-process lock prevents concurrent threads from exporting
    the same run. Rows carry deterministic insert IDs (`run-{id}`, `trial-{id}`,
    `ar-{id}`, `trace-{trial_id}-{step}`), so retries inside BigQuery's
    streaming deduplication window do not create duplicates. Forced re-exports
    after that window expires append duplicate rows.
-   **Partial failures**: Prism streams child rows in chunks via
    `insert_rows_json` without `skip_invalid_rows`, so a rejected row fails its
    chunk while rows in other chunks and tables still land. When BigQuery
    returns row-level errors, Prism still writes the `prism_eval_runs` row so
    landed child rows remain joinable, and saves the error summary on the run
    (`runs.bigquery_export_error`). If a streaming request raises an exception
    outright, export stops before writing `prism_eval_runs` so the run remains
    unexported.
-   **UI status and manual sync**: The evaluation detail page displays the run's
    export status (such as `BQ: Synced`, `BQ: Syncing`, `BQ: Not Synced`, `BQ:
    Unknown`, or `BQ: Failed`). On completed runs when export is enabled and the
    run is not confirmed synced (or failed), the UI shows a **Sync to BigQuery**
    button. Every click triggers a forced re-export (`force=True`), so clicking
    it on a partially exported or `BQ: Unknown` run that already landed in
    BigQuery can append duplicate rows once the deduplication window has passed.

Prism creates missing datasets and tables automatically on export, but it does
not alter existing table schemas. If your dataset predates the `scored_trials`
column on `prism_eval_runs`, add it once manually:

```sql
ALTER TABLE `<project>.<dataset>.prism_eval_runs` ADD COLUMN scored_trials INT64;
```

`scored_trials` counts the trials included in the `accuracy` average (failed
trials plus completed trials with a score). `total_trials` counts every trial in
the run, including unscored trials without weighted assertions.

### Backfill CLI

Export historical runs from the command line with
`scripts/export_to_bigquery.py`:

```bash
# Export a specific run (any status):
uv run python scripts/export_to_bigquery.py --run-id 7 --project "my-gcp-project"

# Export all completed runs for a specific agent:
uv run python scripts/export_to_bigquery.py --agent-id 1 --project "my-gcp-project"

# Backfill all completed runs missing from BigQuery:
uv run python scripts/export_to_bigquery.py --all --project "my-gcp-project"

# Force re-export (skips the already-exported check):
uv run python scripts/export_to_bigquery.py --all --project "my-gcp-project" --force
```

`--force` skips the already-exported check and appends rows instead of replacing
them.

If `BIGQUERY_EXPORT_PROJECT`, `BIGQUERY_EXPORT_DATASET`, and
`BIGQUERY_EXPORT_LOCATION` are set in `.env`, you can omit `--project`,
`--dataset`, and `--location` (or pass them to override `.env` for a single
run).

## Deployment

> [!WARNING]
>
> **Prism has no built-in authentication or authorization.** Anyone who can
> reach the service can view agents, suites, and runs; edit agent configuration;
> and start evaluations that incur Gemini Data Analytics and Vertex AI charges.
> Always place authentication in front of it (for example, Cloud Run with
> `--no-allow-unauthenticated`, or Identity-Aware Proxy).
>
> Looker client secrets are stored in plain text in PostgreSQL. Restrict access
> to the database and use a Looker API user scoped to read-only access on the
> models it needs.

Deploy from a source checkout or the Docker image, not from a built wheel or
sdist. Importing `prism.prod` runs `alembic upgrade head`, and `alembic.ini` and
`alembic/versions/` sit outside `src/`, so they are not included in packaged
distributions.

### Docker

Build the image:

```bash
docker build -t prism-app .
```

The `Dockerfile` runs Gunicorn directly from `/app/.venv` with 1 worker, 8
threads, and `--timeout` hardcoded to `3600` (ignoring `TIMEOUT`). It wraps the
command in `/bin/sh -c "exec ..."` so Cloud Run's `PORT` expands while Gunicorn
stays PID 1 and receives `SIGTERM`.

To connect the container to a local `postgres_local` container, attach both to a
shared Docker network and override `DATABASE_URL` with the container name. With
only `--env-file .env`, the app exits at startup because `localhost:5432` is the
app container itself. Use this instead:

```bash
docker network create prism-net
docker network connect prism-net postgres_local

docker run -p 8080:8080 \
  --network prism-net \
  --user "$(id -u)" \
  --env-file .env \
  -e DATABASE_URL="postgresql://$(whoami):YOUR_DB_PASS@postgres_local:5432/prism" \
  -v "$HOME/.config/gcloud/application_default_credentials.json:/adc.json:ro" \
  -e GOOGLE_APPLICATION_CREDENTIALS=/adc.json \
  prism-app
```

Replace `YOUR_DB_PASS` with the password you passed to `setup_postgres.sh` (or
`CHANGEME-local-only` if left unset). Docker's `-e` flag overrides the
`DATABASE_URL` value from `.env`.

Because the image does not include `gcloud`, mount your host Application Default
Credentials file and set `GOOGLE_APPLICATION_CREDENTIALS=/adc.json` for Gemini
Data Analytics and Vertex AI calls. Outside Docker and on Cloud Run, leave it
unset.

The `--user "$(id -u)"` flag lets the container read a mode-`600` host ADC file
(the image defaults to a non-root `prism` user). Running as your uid is safe
because Prism writes nothing to disk in normal operation. The exception is
`PRISM_AGENT_BACKEND=record`, which needs write access to `PRISM_CASSETTE_DIR`
(see [Recorded Agent Responses](#recorded-agent-responses)). Omit `--user` if you
are not mounting host credentials.

### Cloud Run and Cloud SQL

For Google Cloud deployments, run Prism on Cloud Run backed by Cloud SQL
(PostgreSQL).

#### IAM Roles

Keep the runtime service account separate from the build and deploy identity.

Grant the Cloud Run **runtime** service account only what the application uses:

-   `Cloud SQL Client`
-   `Vertex AI User` (for Gen AI evaluation calls)
-   `Gemini Data Analytics Data Agent Owner` and `Gemini Data Analytics Data
    Agent Creator` (required by the onboarding pages; `Gemini Data Analytics
    Data Agent User` is sufficient if you only evaluate existing agents)
-   `Secret Manager Secret Accessor` (scoped to the individual secrets it reads)
-   `BigQuery User` on the project and `BigQuery Data Viewer` on the target
    datasets if your agents query BigQuery
-   For `BIGQUERY_EXPORT_ENABLED=true`: grant `BigQuery User` on the export
    project (provides `bigquery.datasets.create` and `bigquery.jobs.create`,
    needed because each export calls `create_dataset`) and `BigQuery Data
    Editor` on `BIGQUERY_EXPORT_DATASET` if pre-created. If Prism creates the
    dataset itself, BigQuery grants ownership automatically. For stricter least
    privilege, replace `BigQuery User` with `BigQuery Job User` plus a custom
    project role granting `bigquery.datasets.create`.

The separate **build and deploy** identity (for example, the Cloud Build service
account used by `gcloud builds submit` or `gcloud run deploy --source`) needs
`Cloud Build Service Account`. Do not assign that role to the runtime service
account.

#### Deployment Steps

> [!WARNING]
>
> **Cloud Run CPU, memory, and scaling limits.** Prism runs background worker
> threads and spawns Python subprocesses for evaluation trials. Set these flags
> on Cloud Run:
>
> -   `--no-cpu-throttling`: Prevents Cloud Run from freezing background
>     evaluators between HTTP requests.
> -   `--memory=1024Mi` (minimum): Leaves headroom for spawned trial
>     subprocesses.
> -   `--max-instances=1`: Each instance starts its own worker pool, stores
>     trial PIDs on PostgreSQL trial rows, and checks them against its local
>     process table. Multiple instances break queue ordering and can interfere
>     with each other's running trials.
>
> Scheduled runs only execute while a Cloud Run service instance is running, so
> set `--min-instances=1` if you use cron schedules. You can also trigger due
> schedules from Cloud Scheduler with a Cloud Run Job running
> `/app/.venv/bin/python -m prism.cli trigger-schedules` (`/app/.venv/bin` is
> not on `PATH` in the image), but that command only queues `PENDING` runs in
> PostgreSQL and exits without starting the worker pool; queued runs still wait
> until a service instance is running.

1.  Build and push the container image to Artifact Registry.
2.  Create a Cloud SQL PostgreSQL instance and a dedicated database user for
    Prism rather than using the `postgres` superuser.
3.  Store the database password in Secret Manager.
4.  Deploy with `gcloud run deploy` using the dedicated runtime service account,
    authentication (`--no-allow-unauthenticated` or Identity-Aware Proxy), the
    resource flags above, your Cloud SQL connection settings,
    `PRISM_GDA_PROJECTS`, and `PRISM_GENAI_CLIENT_PROJECT`. If you use
    `DB_IP_TYPE=PRIVATE`, also configure VPC egress:

```bash
gcloud run deploy prism-app \
  --image ARTIFACT_REGISTRY_IMAGE_URL \
  --region us-central1 \
  --service-account YOUR_RUNTIME_SERVICE_ACCOUNT \
  --no-allow-unauthenticated \
  --no-cpu-throttling \
  --memory=1024Mi \
  --max-instances=1 \
  --add-cloudsql-instances YOUR_INSTANCE_CONNECTION_NAME \
  --set-env-vars "INSTANCE_CONNECTION_NAME=YOUR_INSTANCE_CONNECTION_NAME,DB_NAME=prism,DB_USER=YOUR_DB_USER,PRISM_GDA_PROJECTS=YOUR_PROJECT,PRISM_GENAI_CLIENT_PROJECT=YOUR_PROJECT" \
  --set-secrets "DB_PASS=YOUR_SECRET_NAME:latest"
```

#### Troubleshooting Cloud SQL Connectivity

To test Cloud SQL connectivity outside the web app, run
`scripts/check_cloud_sql_connection.py` from a source checkout (it is excluded
from the Docker image by `.dockerignore`, ignores `.env`, and also honors
`DB_IP_TYPE`):

```bash
INSTANCE_CONNECTION_NAME=... DB_USER=... DB_PASS=... DB_NAME=prism \
  uv run python scripts/check_cloud_sql_connection.py
```

## Testing

### Unit and Integration Tests

```bash
./scripts/run_tests.sh
```

This script loads `.env`, verifies `TEST_DATABASE_URL` is set, sets
`DATABASE_URL` to the same value, and forwards any extra arguments to `pytest`.
Both variables must match because evaluation trials execute in spawned
subprocesses that read `DATABASE_URL` at import time rather than inheriting
pytest fixtures.

`tests/db_guard.py` stops the tests from running against a non-test database
when `tests/conftest.py` is imported. If `TEST_DATABASE_URL` is unset (such as
in a direct `pytest` run), it falls back to
`postgresql:///prism_test?host=/var/run/postgresql`. It raises
`UnsafeTestDatabaseError` if:

-   The database name is not `test` or `e2e` and does not end with `_test`,
    `-test`, `_e2e`, or `-e2e`.
-   The host is not local (`localhost`, `127.0.0.1`, `::1`, empty, or
    `/var/run/postgresql`).
-   An exported `DATABASE_URL` differs from the resolved test database URL.

Once validation passes, `db_guard.py` clears `INSTANCE_CONNECTION_NAME`, binds
the process-global SQLAlchemy engine and sessionmaker to the test database, and
exports `DATABASE_URL` for child processes.

By default, `pyproject.toml` excludes the `e2e` and `live` markers. The default
suite covers:

-   `tests/services` and `tests/repositories`: Server services and database
    repositories against the test database.
-   `tests/clients`: Gemini Data Analytics and Gen AI client tests with mocked
    transports (no cassettes or network calls).
-   `tests/ui`: Dash callback dispatch through the Flask test client plus UI
    component and formatting tests (no browser required).
-   `tests/integration`: Full execution flows through `ExecutionService` with
    mocked agent clients, plus PostgreSQL integration tests for scheduled
    evaluations.
-   Top-level `tests/test_*.py`: Client facade, CLI, cron, recording, migration,
    database guard, and package-isolation tests.

### Recorded Agent Responses

Calls to the Gemini Data Analytics and Vertex AI Gen AI APIs pass through a
cassette layer in `src/prism/server/clients/recording.py`, controlled by
`PRISM_AGENT_BACKEND`:

-   `live` (default): Sends calls to the real APIs.
-   `record`: Calls the real APIs and writes each response to a cassette file.
-   `replay`: Serves responses from cassettes. A missing cassette raises an
    error rather than falling back to the network.

Cassettes default to `tests/cassettes`, or the path set in `PRISM_CASSETTE_DIR`.
Both `tests/cassettes/` and `tests/e2e/cassettes/` are in `.gitignore`. Inspect
cassettes before committing them because they contain real API responses.

### Browser End-to-End Tests

```bash
./scripts/run_e2e.sh
```

The Playwright specs in `tests/e2e/` drive Chromium against a local Gunicorn
server. By default, agent responses are replayed from synthetic cassettes
generated at runtime from `tests/e2e/traces.py`, so the suite runs offline
without Google Cloud credentials or billing.

These tests use a dedicated database because the unit suite drops tables between
tests while the E2E suite keeps a live server running. If `E2E_DATABASE_URL` is
unset, `./scripts/run_e2e.sh` derives it from `TEST_DATABASE_URL` by stripping a
trailing `_test` and appending `_e2e` (for example, `prism_test` becomes
`prism_e2e`). Whether `E2E_DATABASE_URL` is set explicitly or derived, the
script creates the database if it does not exist. `tests/db_guard.py` enforces
the `test`/`e2e` suffix rule above, and `tests/e2e/conftest.py` also requires
`e2e` in the name, so valid E2E database names match that rule and contain `e2e`
(for example, `prism_e2e` or `prism_e2e_test`).

Playwright and its pytest plugins are in the optional `e2e` dependency group, so
`./scripts/run_tests.sh` does not install them. The first run of
`./scripts/run_e2e.sh` downloads Chromium into `~/.cache/ms-playwright` on Linux
(or `~/Library/Caches/ms-playwright` on macOS).

## Working on Prism

### Package Boundaries

Prism separates its packages into four layers:

-   `prism.common`: Shared Pydantic models (`prism.common.schemas`) and cron
    utilities (`prism.common.cron`). Must not import any other `prism` package.
-   `prism.server`: Database models, repositories, external API clients, and
    services.
-   `prism.client`: In-process facade over `prism.server` services. Must not
    import `prism.ui`.
-   `prism.ui`: Dash web application. May import from `prism.client` and
    `prism.common`, and **must never import `prism.server`**. When the UI needs
    new server functionality, add a method to the corresponding client under
    `src/prism/client/`.

Three AST-based tests in the default suite enforce these boundaries:
`tests/test_common_isolation.py`, `tests/test_client_isolation.py`, and
`tests/test_ui_isolation.py`.

### Adding a UI Callback

Place callbacks in `src/prism/ui/callbacks/<area>_callbacks.py` and import the
module in `src/prism/ui/callbacks/__init__.py`. Importing the package registers
the callbacks with Dash (`register_all_callbacks()` is an empty function that
makes the import explicit at startup), so an unimported module's callbacks will
not run.

Define component IDs as constants rather than string literals: shared IDs go in
`src/prism/ui/ids.py`, and page-specific IDs go next to the page (for example,
`src/prism/ui/pages/agent_ids.py`). Wrap callbacks with `typed_callback` from
`src/prism/ui/utils.py`, which accepts `(id, property)` tuples or Dash
dependency objects and attaches standard error handling.

### Database Migrations

Migrations live in `alembic/versions/`. To generate a new migration:

```bash
uv run alembic revision --autogenerate -m "short description"
```

Make sure your target database is at `head` first. `alembic/env.py` connects
using `settings.final_database_url`, so if `INSTANCE_CONNECTION_NAME` is set it
targets Cloud SQL instead of `DATABASE_URL`. Inspect the generated file before
committing: autogenerate can miss some schema changes and will propose dropping
tables for any model not registered on `Base`.

`tests/test_migrations.py` runs in the default suite and verifies that:

-   The migration chain has a single head.
-   Every file in `alembic/versions/` is reachable from that head.
-   Migrating an empty database to `head` matches the SQLAlchemy models
    (including server defaults).
-   The fallback path literal in `src/prism/prod.py` resolves to the
    repository's `alembic.ini` (`tests/test_alembic_config_paths.py` tests
    loading `alembic.ini` from outside the repository root).

#### Destructive Migrations

The following revisions drop or rewrite existing data. Fresh installs are
unaffected, but back up your database before upgrading past them. In chain
order:

-   `0d306800fe55`: Drops `examples.asserts` (legacy JSON column) with no data
    migration. Downgrade re-adds the column empty.
-   `7cdc4df909dc`: Creates `assertions`, `assertion_snapshots`,
    `assertion_results`, and `suggested_assertions` empty, then drops
    `example_snapshots.asserts` and `trials.assertion_results`. Existing suites
    lose their assertions and past runs lose assertion results.
-   `e8fe334fbbf5`: Drops `runs.passed_examples`, `runs.total_examples`, and
    `runs.failed_examples` (now derived from trials). Downgrade re-adds them
    with a server default of `0`.
-   `827a40689071`: Drops the datasource columns (`datasource_type`,
    `datasource_config`, `datasource_name`) from `test_suites` and
    `test_suite_snapshots`, and drops `trials.score` (now computed from
    assertion results).
-   `ed2ab69fa339`: Drops `trials.service_duration_ms`.
-   `8c6080c6545f`: Drops `agents.env`. Downgrade re-adds the column with every
    row set to `PROD` (matching `499b6db4e31b`, which previously mapped
    `PUBLISHED` to `PROD`), so other prior values are not restored.
-   `87d5db0c5bc2`: Normalizes `agents.location` in place, replacing empty or
    `NULL` values with `global` while trimming and lowercasing existing values.
    Downgrade drops the server default and keeps the lowercased values (location
    lookups are case-insensitive).

## Contributing

See [`CONTRIBUTING.md`](CONTRIBUTING.md) for the Contributor License Agreement
and pull request review process, and [`SECURITY.md`](SECURITY.md) for reporting
security issues.

## License

Apache License 2.0. See [`LICENSE`](LICENSE) for the full text. Source files
carry the Apache-2.0 header, except for the plain-text prompt templates under
`src/prism/server/services/prompts/` (which have no comment syntax and are sent
whole to the model), the JSON test fixture at
`tests/integration/data/success_response.json`, and the generated `uv.lock`
file.
