"""MBP snapshots, publications, and the indexed public projection."""

from alembic import op

revision = "0001"
down_revision = None

DDL = """
CREATE TABLE accounts (
    id uuid PRIMARY KEY,
    github_id bigint UNIQUE NOT NULL,
    login text NOT NULL,
    attribution text,
    invited boolean NOT NULL DEFAULT false,
    admin boolean NOT NULL DEFAULT false
);
CREATE TABLE invitations (
    github_id bigint PRIMARY KEY,
    created_by uuid NOT NULL REFERENCES accounts,
    created_at timestamptz NOT NULL DEFAULT now()
);
CREATE TABLE sessions (
    digest text PRIMARY KEY,
    owner_id uuid NOT NULL REFERENCES accounts,
    csrf text NOT NULL,
    expires_at timestamptz NOT NULL
);
CREATE TABLE oauth_states (
    digest text PRIMARY KEY,
    verifier text NOT NULL,
    expires_at timestamptz NOT NULL
);
CREATE TABLE tokens (
    id uuid PRIMARY KEY,
    owner_id uuid NOT NULL REFERENCES accounts,
    digest text UNIQUE NOT NULL,
    label text NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now(),
    expires_at timestamptz NOT NULL,
    revoked_at timestamptz
);
CREATE INDEX tokens_owner ON tokens (owner_id);
CREATE TABLE catalog_instances (
    id text PRIMARY KEY,
    name text NOT NULL,
    uncompressed_bytes bigint NOT NULL
);
CREATE INDEX catalog_instances_name ON catalog_instances (name, id);
CREATE TABLE catalog_entries (
    suite text NOT NULL,
    version integer NOT NULL,
    manifest_digest text NOT NULL,
    name text NOT NULL,
    instance_id text NOT NULL REFERENCES catalog_instances,
    source text NOT NULL,
    PRIMARY KEY (suite, version, manifest_digest, name)
);
CREATE INDEX catalog_entries_instance ON catalog_entries (instance_id, suite);
CREATE TABLE experiments (
    id uuid PRIMARY KEY,
    owner_id uuid NOT NULL REFERENCES accounts,
    client_id uuid NOT NULL,
    plan_digest text NOT NULL,
    jcs bytea NOT NULL,
    payload jsonb NOT NULL,
    UNIQUE (owner_id, client_id)
);
CREATE INDEX experiments_client ON experiments (client_id);
CREATE TABLE experiment_instances (
    experiment_id uuid NOT NULL REFERENCES experiments,
    instance_id text NOT NULL REFERENCES catalog_instances,
    jcs bytea NOT NULL,
    payload jsonb NOT NULL,
    PRIMARY KEY (experiment_id, instance_id)
);
CREATE TABLE configurations (
    id text PRIMARY KEY,
    jcs bytea NOT NULL,
    payload jsonb NOT NULL
);
CREATE TABLE tasks (
    experiment_id uuid NOT NULL REFERENCES experiments,
    task_id bigint NOT NULL,
    instance_id text NOT NULL,
    config_id text NOT NULL REFERENCES configurations,
    repetition bigint NOT NULL,
    jcs bytea NOT NULL,
    payload jsonb NOT NULL,
    PRIMARY KEY (experiment_id, task_id),
    FOREIGN KEY (experiment_id, instance_id) REFERENCES experiment_instances,
    UNIQUE(experiment_id, instance_id, config_id, repetition)
);
CREATE TABLE environments (
    experiment_id uuid NOT NULL REFERENCES experiments,
    environment_id uuid NOT NULL,
    jcs bytea NOT NULL,
    payload jsonb NOT NULL,
    PRIMARY KEY (experiment_id, environment_id)
);
CREATE TABLE observations (
    id uuid PRIMARY KEY,
    digest text UNIQUE NOT NULL,
    first_published_at timestamptz
);
CREATE TABLE assessments (
    observation_id uuid NOT NULL REFERENCES observations,
    version text NOT NULL,
    target text NOT NULL,
    payload jsonb NOT NULL,
    PRIMARY KEY (observation_id, version, target)
);
CREATE TABLE runs (
    experiment_id uuid NOT NULL REFERENCES experiments,
    run_id uuid NOT NULL,
    task_id bigint NOT NULL,
    attempt_no bigint NOT NULL,
    environment_id uuid NOT NULL,
    observation_id uuid NOT NULL REFERENCES observations,
    jcs bytea NOT NULL,
    payload jsonb NOT NULL,
    PRIMARY KEY (experiment_id, run_id),
    FOREIGN KEY (experiment_id, task_id) REFERENCES tasks,
    FOREIGN KEY (experiment_id, environment_id) REFERENCES environments,
    UNIQUE (experiment_id, task_id, attempt_no)
);
CREATE INDEX runs_observation ON runs (observation_id);
CREATE TABLE archives (
    bundle_id text PRIMARY KEY,
    manifest jsonb NOT NULL,
    sha256 text NOT NULL,
    public_zip bytea NOT NULL
);
CREATE TABLE receipts (
    id uuid PRIMARY KEY,
    owner_id uuid NOT NULL REFERENCES accounts,
    experiment_id uuid NOT NULL REFERENCES experiments,
    bundle_id text NOT NULL REFERENCES archives,
    consent_version text NOT NULL,
    policy_version integer NOT NULL,
    attribution text NOT NULL,
    state text NOT NULL DEFAULT 'pending_review'
        CHECK (state IN ('pending_review', 'published', 'rejected', 'withdrawn')),
    received_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    published_at timestamptz,
    tasks integer NOT NULL,
    runs integer NOT NULL,
    environments integer NOT NULL,
    UNIQUE (owner_id, bundle_id)
);
CREATE INDEX receipts_open ON receipts (state, received_at);
CREATE INDEX receipts_experiment ON receipts (experiment_id, state);
CREATE INDEX receipts_bundle ON receipts (bundle_id, state);
CREATE TABLE receipt_archives (
    receipt_id uuid PRIMARY KEY REFERENCES receipts,
    raw_sha256 text NOT NULL,
    raw_zip bytea NOT NULL
);
CREATE TABLE bundle_runs (
    receipt_id uuid NOT NULL REFERENCES receipts,
    experiment_id uuid NOT NULL,
    run_id uuid NOT NULL,
    PRIMARY KEY (receipt_id, run_id),
    FOREIGN KEY (experiment_id, run_id) REFERENCES runs
);
CREATE INDEX bundle_runs_run ON bundle_runs (experiment_id, run_id, receipt_id);
CREATE TABLE moderation_events (
    id uuid PRIMARY KEY,
    receipt_id uuid NOT NULL REFERENCES receipts,
    actor_id uuid NOT NULL REFERENCES accounts,
    state text NOT NULL,
    reason text,
    created_at timestamptz NOT NULL DEFAULT clock_timestamp()
);
CREATE INDEX moderation_receipt ON moderation_events (receipt_id, created_at);
CREATE TABLE staged (
    id uuid PRIMARY KEY,
    owner_id uuid NOT NULL REFERENCES accounts,
    bundle_id text NOT NULL,
    summary jsonb NOT NULL,
    raw_zip bytea NOT NULL,
    expires_at timestamptz NOT NULL
);
CREATE INDEX staged_expires ON staged (expires_at, owner_id);
CREATE TABLE public_rows (
    experiment_id uuid NOT NULL,
    run_id uuid NOT NULL,
    observation_id uuid NOT NULL REFERENCES observations,
    task_id bigint NOT NULL,
    attempt_no bigint NOT NULL,
    source_count integer NOT NULL CHECK (source_count > 0),
    activated_at timestamptz NOT NULL,
    published_at timestamptz NOT NULL,
    instance_id text NOT NULL REFERENCES catalog_instances,
    instance_name text NOT NULL,
    solver text NOT NULL,
    solver_version text,
    cpu text,
    ram_bytes bigint,
    threads bigint NOT NULL,
    rows bigint,
    cols bigint,
    nnz bigint,
    wall double precision,
    peak_bytes bigint,
    status text NOT NULL,
    seed bigint,
    config_id text NOT NULL REFERENCES configurations,
    time_limit double precision,
    wall_limit double precision,
    memory_limit bigint,
    target_gap double precision,
    container boolean,
    target_met boolean,
    gap_kind text NOT NULL,
    gap_value double precision,
    PRIMARY KEY (experiment_id, run_id),
    FOREIGN KEY (experiment_id, run_id) REFERENCES runs
);
CREATE INDEX public_rows_observation ON public_rows (observation_id, experiment_id);
CREATE INDEX public_rows_published ON public_rows (published_at DESC, observation_id);
CREATE INDEX public_rows_primary ON public_rows (published_at DESC, observation_id) WHERE attempt_no = 1;
CREATE INDEX public_rows_latest ON public_rows (experiment_id, task_id, attempt_no DESC);
CREATE INDEX public_rows_instance ON public_rows (instance_id, published_at DESC, observation_id);
CREATE INDEX public_rows_solver ON public_rows (solver, published_at DESC, observation_id);
CREATE INDEX public_rows_cpu ON public_rows (cpu, published_at DESC, observation_id);
CREATE INDEX public_rows_status ON public_rows (status, published_at DESC, observation_id);
CREATE INDEX public_rows_wall ON public_rows (wall, observation_id);
CREATE TABLE dataset_releases (
    version text PRIMARY KEY,
    created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    meta jsonb NOT NULL,
    archive bytea NOT NULL,
    withdrawn_at timestamptz
);
CREATE TABLE dataset_sources (
    version text NOT NULL REFERENCES dataset_releases,
    receipt_id uuid NOT NULL REFERENCES receipts,
    PRIMARY KEY (version, receipt_id)
);
CREATE INDEX dataset_sources_receipt ON dataset_sources (receipt_id);
"""


def upgrade():
    for statement in DDL.split(";"):
        if statement.strip():
            op.execute(statement)


def downgrade():
    for table in (
        "dataset_sources", "dataset_releases", "public_rows", "staged", "moderation_events",
        "bundle_runs", "receipt_archives", "receipts", "archives", "runs", "assessments",
        "observations", "environments", "tasks", "configurations", "experiment_instances",
        "experiments", "catalog_entries", "catalog_instances", "tokens", "oauth_states",
        "sessions", "invitations", "accounts",
    ):
        op.drop_table(table)
