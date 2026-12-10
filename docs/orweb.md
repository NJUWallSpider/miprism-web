# ORWeb deployment

The public origin is https://118.195.234.214. Caddy serves TCP 443 and uses
Let's Encrypt short-lived IP certificates and TLS-ALPN-01. Caddy persists its
certificate state in caddy_data. Nginx serves the existing laboratory HTTP site.
Docker Engine and Compose are installed from the Ubuntu packages.

## Build and transfer

Use the [native Linux workflow](../README.md#native-linux-development) for
development and acceptance testing on V100. To deliver images to ORWeb, use
an amd64 builder with Docker and network access to the image registries.

    ./scripts/protocol-wheel
    docker buildx build --platform linux/amd64 --load \
      -f services/api/Dockerfile -t miprism-web-api:v0.2.0 .
    docker buildx build --platform linux/amd64 --load \
      -f apps/web/Dockerfile -t miprism-web-ui:v0.2.0 .
    docker pull --platform linux/amd64 caddy:2.11.9-alpine
    docker pull --platform linux/amd64 postgres:17-alpine
    mkdir -p .build/deploy
    docker image save --platform linux/amd64 miprism-web-api:v0.2.0 \
      miprism-web-ui:v0.2.0 caddy:2.11.9-alpine postgres:17-alpine \
      | gzip -1 > .build/deploy/images.tar.gz
    (cd .build/deploy && shasum -a 256 images.tar.gz > images.sha256)

Stage the image archive, checksum, compose.yaml, compose.orweb.yaml and the
deploy directory in ~/.local/state/miprism-web/incoming/v0.2.0 on ORWeb. The
installer verifies the image archive and starts Compose with offline images.
Build the Runner wheel from the updated CLI checkout for the public installer.
Stage it beside the image archive as miprism-0.2.0-py3-none-any.whl. The build
and validation can run on V100. ORWeb can import verified amd64 images without
pulling from external registries.

    uv build --wheel ../miprism --out-dir .build/runner

    sudo bash ~/.local/state/miprism-web/incoming/v0.2.0/deploy/install-orweb \
      ~/.local/state/miprism-web/incoming/v0.2.0 v0.2.0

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

Set MIPRISM_MBP12_ENABLED=1 after the database upgrade and storage restoration
exercise. Check the advertised capabilities and the original Quick v1 link
before this change. For a read-only rollback, set MIPRISM_UPLOADS_ENABLED=0
and MIPRISM_MBP12_ENABLED=0 and keep the API at the deployed schema revision.
Set MIPRISM_UI_IMAGE_TAG to the previous frontend tag to roll back only the
interface. To recover a full older release, restore its pre-upgrade database
backup into a separate PostgreSQL instance and verify its readiness before
switching traffic.

Run the release job after approval of the source snapshots. The job reads a
consistent database snapshot and publishes a versioned archive to the private
packages volume.

    sudo miprism-compose run --rm --no-deps -T api python -m miprism_web.manage release v0.2.0

## Backup, recovery and availability

Provide an age X25519 public recipient file named backup-recipient alongside
the upload archive on ORWeb to install encrypted daily backups. Generate a
compatible identity with age-keygen -pq=false when using age 1.4 on the
workstation and age 1.2 on ORWeb. Keep the private identity on the backup
operator's workstation. The timer writes to
~/.local/state/miprism-web/backups on ORWeb. Run scripts/pull-orweb-backups from
the workstation over SSH to replicate them. Inspect backup age and the timer
status as part of routine operations.

The current encrypted archive contains database.dump and storage.tar from
the same exported database snapshot. Decrypt it into a private directory.
Restore database.dump with pg_restore in an isolated PostgreSQL instance and
pipe storage.tar into python -m miprism_web.manage restore-files with
MIPRISM_STORAGE pointing at an empty isolated directory. The storage restore
checks the byte count and digest of every file. Verify receipt visibility,
public profile reads, one CLI package round-trip and a fixed dataset download.
Earlier .dump.age backups contain a PostgreSQL dump.

Check free bytes, inode capacity, migration revision, Caddy renewal, upload
expiry and error rates. The daily backup collects old unreferenced CAS files
after writing its encrypted artifact. Use manage gc without --apply for a
preview.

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

For the v0.2.0 read test, run performance.sql with -v attempts=1, then run
observability_load.py seed in the same isolated database and storage directory.
Set MIPRISM_PERF_ORIGIN and run observability_load.py read. Measure the first
request separately from repeated 20-way samples and keep the declared
trajectory counts with the timing report.

Run package_load.py against a loopback test server with an actual public
240-attempt Runner package. Use --preload to time a browser import and then
measure repeated commits with previously verified blocks. The test performs
commits with and without 20 concurrent readers.
