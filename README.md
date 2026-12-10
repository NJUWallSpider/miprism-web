# miprism Community Benchmarks

A public explorer for reproducible mixed-integer optimization measurements.
The [Runner](https://github.com/NJUWallSpider/miprism) executes benchmarks and
packages immutable MBP snapshots. Web accepts MBP 1.0 and 1.1 ZIPs and resumable
MBP 1.2 packages, then serves approved results, model features and run traces.

## Native Linux development

Run PostgreSQL 17, Python 3.12 and Node 24 on a Linux host such as V100.
Create a dedicated database and set MIPRISM_DATABASE_URL,
MIPRISM_STORAGE to a private writable directory, and
MIPRISM_SESSION_SECRET to at least 32 bytes. For the isolated development
environment, use MIPRISM_PUBLIC_ORIGIN=http://127.0.0.1:18080,
MIPRISM_DEV_AUTH=1 and MIPRISM_MBP12_ENABLED=1.

From the repository root, install the protocol and migrate the database.

    ./scripts/protocol-wheel
    uv sync --project services/api --locked --python 3.12
    uv pip install --python services/api/.venv/bin/python --no-deps .build/wheels/miprism_protocol-1.2.0-py3-none-any.whl
    (cd services/api && .venv/bin/alembic upgrade head && PYTHONPATH=src .venv/bin/python -m miprism_web.manage seed-catalog)
    pnpm -C apps/web install --frozen-lockfile

Start the two processes in separate shells with the same environment.

    PYTHONPATH=services/api/src services/api/.venv/bin/uvicorn miprism_web.main:create_app --factory --host 127.0.0.1 --port 18081
    INTERNAL_API_URL=http://127.0.0.1:18081 pnpm -C apps/web dev --hostname 127.0.0.1 --port 18080

If Linux runs on a remote host, forward port 18080 from the workstation.
Run Playwright against the same tunnel.

    ssh -NT -L 18080:127.0.0.1:18080 V100

Open [Benchmarks](http://127.0.0.1:18080/benchmarks) and the
[API reference](http://127.0.0.1:18080/api/v1/docs).

## Local start with Compose

Install Docker with Compose and uv. Create the protocol-only wheel from the
pinned Runner revision, then start Web, API, PostgreSQL and Caddy.

    ./scripts/protocol-wheel
    cp .env.example .env
    docker compose -f compose.yaml -f compose.local.yaml up --build --wait

The local profile starts with an empty public database. The example enables
development authentication on the loopback origin. ORWeb disables it.

## Verification

    uv sync --project services/api --locked --python 3.12
    uv pip install --python services/api/.venv/bin/python --no-deps .build/wheels/miprism_protocol-1.2.0-py3-none-any.whl
    MIPRISM_TEST_DATABASE_URL=postgresql+psycopg://miprism:test@127.0.0.1/miprism_test \
        services/api/.venv/bin/pytest -q services/api/tests

Use an isolated PostgreSQL database with a name beginning with miprism_test.
For Playwright, run the local stack with development authentication and provide
an absolute path to an unpublished test Bundle via MIPRISM_E2E_BUNDLE.
MIPRISM_E2E_PACKAGE adds an MBP 1.2 portable package. MIPRISM_E2E_ORIGIN
selects the isolated service tested by Playwright.

    cd apps/web
    pnpm install --frozen-lockfile
    pnpm typecheck
    pnpm exec playwright install chromium
    pnpm test:e2e

Production release, certificate, backups and recovery procedures are documented
in [ORWeb deployment](docs/orweb.md). The [publication contract](docs/contract.md)
describes compatibility with the Runner and public data semantics.
