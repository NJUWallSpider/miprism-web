# miprism Community Benchmarks

A public explorer for reproducible mixed-integer optimization measurements.
The [Runner](https://github.com/NJUWallSpider/miprism) executes benchmarks and
packages immutable MBP 1.0 snapshots. This repository validates, reviews,
publishes and serves those snapshots.

## Local start

Install Docker with Compose and uv. Create the protocol-only wheel from the
pinned Runner revision, then start Web, API, PostgreSQL and Caddy.

    ./scripts/protocol-wheel
    cp .env.example .env
    docker compose -f compose.yaml -f compose.local.yaml up --build --wait

Open [Benchmarks](http://127.0.0.1:18080/benchmarks) and the
[API reference](http://127.0.0.1:18080/api/v1/docs). The local profile starts
with an empty public database. Development authentication is explicitly enabled
in the example and guarded by the loopback origin. The ORWeb profile disables it.

## Verification

    uv sync --project services/api --locked --python 3.12
    uv pip install --python services/api/.venv/bin/python --no-deps .build/wheels/miprism_protocol-1.1.0-py3-none-any.whl
    MIPRISM_TEST_DATABASE_URL=postgresql+psycopg://miprism:test@127.0.0.1/miprism_test \
        services/api/.venv/bin/pytest -q services/api/tests

Use an isolated PostgreSQL database with a name beginning with miprism_test.
For Playwright, run the local stack with development authentication and provide
an absolute path to an unpublished test Bundle via MIPRISM_E2E_BUNDLE.
MIPRISM_E2E_ORIGIN selects the Compose origin.

    cd apps/web
    pnpm install --frozen-lockfile
    pnpm typecheck
    pnpm exec playwright install chromium
    pnpm test:e2e

Production release, certificate, backups and recovery procedures are documented
in [ORWeb deployment](docs/orweb.md). The [publication contract](docs/contract.md)
describes compatibility with the Runner and public data semantics.
