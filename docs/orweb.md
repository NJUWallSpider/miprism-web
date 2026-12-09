# ORWeb deployment

The public origin is https://118.195.234.214. Caddy serves TCP 443 and uses
Let's Encrypt short-lived IP certificates and TLS-ALPN-01. Caddy persists its
certificate state in caddy_data. Nginx serves the existing laboratory HTTP site.
Docker Engine and Compose are installed from the Ubuntu packages.

## Build and transfer

    ./scripts/protocol-wheel
    docker buildx build --platform linux/amd64 --load \
      -f services/api/Dockerfile -t miprism-web-api:v0.1.0 .
    docker buildx build --platform linux/amd64 --load \
      -f apps/web/Dockerfile -t miprism-web-ui:v0.1.0 .
    docker pull --platform linux/amd64 caddy:2.11.9-alpine
    docker pull --platform linux/amd64 postgres:17-alpine
    mkdir -p .build/deploy
    docker image save --platform linux/amd64 miprism-web-api:v0.1.0 \
      miprism-web-ui:v0.1.0 caddy:2.11.9-alpine postgres:17-alpine \
      | gzip -1 > .build/deploy/images.tar.gz
    (cd .build/deploy && shasum -a 256 images.tar.gz > images.sha256)

Stage the image archive, checksum, compose.yaml, compose.orweb.yaml and the
deploy directory in ~/.local/state/miprism-web/incoming/v0.1.0 on ORWeb. The
installer verifies the image archive and starts Compose with offline images.
Build the Runner wheel from the updated CLI checkout for the public installer.
Stage it beside the image archive as miprism-0.1.0-py3-none-any.whl.

    uv build --wheel ../miprism --out-dir .build/runner

    sudo bash ~/.local/state/miprism-web/incoming/v0.1.0/deploy/install-orweb \
      ~/.local/state/miprism-web/incoming/v0.1.0 v0.1.0

The installer sets up /usr/local/sbin/miprism-compose, a root-owned runtime
configuration and the release links at /opt/miprism-web. Create a GitHub OAuth
App with the callback https://118.195.234.214/api/v1/auth/github/callback and exact
redirect matching. Store the values under MIPRISM_GITHUB_CLIENT_ID and
MIPRISM_GITHUB_CLIENT_SECRET in ~/.config/miprism-web/github.env with mode
0600. The first administrator is GitHub user ID 139349441.

## Enable contributions

Check /healthz and /readyz from outside ORWeb, the IP SAN and certificate
expiration, and a completed GitHub login. The initial runtime configuration
starts with uploads paused. After validation and a backup restoration, set
MIPRISM_UPLOADS_ENABLED=1 in /etc/miprism-web/runtime.env and apply with
sudo miprism-compose up -d --no-build --pull never --wait.

For a release, run the following after approval of the source snapshots.

    sudo miprism-compose exec -T api python -m miprism_web.manage release v0.1.0

## Backup, recovery and availability

Provide an age X25519 public recipient file named backup-recipient alongside
the upload archive on ORWeb to install encrypted daily backups. Generate a
compatible identity with age-keygen -pq=false when using age 1.4 on the
workstation and age 1.2 on ORWeb. Keep the private identity on the backup
operator's workstation. The timer writes to
~/.local/state/miprism-web/backups on ORWeb. Run scripts/pull-orweb-backups from
the workstation over SSH to replicate them. Inspect backup age and the timer
status as part of routine operations.

Restore by streaming age --decrypt into pg_restore against an isolated
PostgreSQL instance. Verify experiment, receipt, public observation and dataset
counts before using a recovery copy. The normal rollback points the release
link back at the previous bundle and its image tag after checking migration
compatibility. Preserve the PostgreSQL volume and Caddy certificate volume
across upgrades. Compose logs include route templates and latency. Review
free space, database health, pending review counts and Caddy renewal status.

    sudo miprism-compose ps
    sudo miprism-compose logs --tail=50 caddy api
    sudo systemctl status miprism-backup.timer

## Performance verification

Migrate and seed a dedicated miprism_perf database, then run
services/api/tests/performance.sql against it. Start a separate API with that
database and localhost development authentication. Run
services/api/tests/benchmark.py with the API origin in MIPRISM_PERF_ORIGIN.
The benchmark sends 20 concurrent read requests and submits 240-attempt
synthetic snapshots to the isolated service.
