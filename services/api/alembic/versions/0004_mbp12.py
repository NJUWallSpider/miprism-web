"""Durable MBP 1.2 package declarations and resumable private uploads."""

from alembic import op

revision = "0004"
down_revision = "0003"

DDL = """
CREATE TABLE bundles (
    bundle_id text PRIMARY KEY,
    protocol_version text NOT NULL CHECK (protocol_version IN ('1.0','1.1','1.2')),
    manifest jsonb NOT NULL
);
INSERT INTO bundles SELECT bundle_id, manifest->>'protocol_version', manifest FROM archives;
ALTER TABLE archives ADD FOREIGN KEY (bundle_id) REFERENCES bundles;
ALTER TABLE receipts DROP CONSTRAINT receipts_bundle_id_fkey;
ALTER TABLE receipts ADD FOREIGN KEY (bundle_id) REFERENCES bundles;
ALTER TABLE experiments ADD COLUMN protocol_family text NOT NULL DEFAULT 'legacy'
    CHECK (protocol_family IN ('legacy','1.2'));

ALTER TABLE experiment_instances DROP CONSTRAINT experiment_instances_instance_id_fkey;
ALTER TABLE experiment_instances ADD CHECK (instance_id ~ '^sha256:[0-9a-f]{64}$');
ALTER TABLE public_rows DROP CONSTRAINT public_rows_instance_id_fkey;
ALTER TABLE public_rows ADD FOREIGN KEY (experiment_id,instance_id) REFERENCES experiment_instances;

CREATE TABLE mbp12_packages (
    bundle_id text PRIMARY KEY REFERENCES bundles,
    manifest_jcs bytea NOT NULL,
    index_sha256 text NOT NULL,
    index_bytes integer NOT NULL CHECK (index_bytes > 0),
    blob_bytes bigint NOT NULL CHECK (blob_bytes >= 0),
    expanded_bytes bigint NOT NULL CHECK (expanded_bytes >= 0),
    blobs integer NOT NULL CHECK (blobs >= 0),
    summary jsonb NOT NULL
);
CREATE TABLE blobs (
    sha256 text PRIMARY KEY CHECK (sha256 ~ '^[0-9a-f]{64}$'),
    stored_bytes integer NOT NULL CHECK (stored_bytes > 0),
    expanded_bytes integer NOT NULL CHECK (expanded_bytes > 0),
    validated_at timestamptz NOT NULL DEFAULT clock_timestamp()
);
CREATE TABLE upload_sessions (
    id uuid PRIMARY KEY,
    owner_id uuid NOT NULL REFERENCES accounts,
    bundle_id text NOT NULL,
    client_id uuid NOT NULL,
    consent_version text NOT NULL,
    index_bytes integer NOT NULL CHECK (index_bytes > 0),
    reserved_bytes bigint NOT NULL CHECK (reserved_bytes >= 0),
    preview boolean NOT NULL DEFAULT false,
    summary jsonb NOT NULL,
    created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    expires_at timestamptz NOT NULL,
    receipt_id uuid REFERENCES receipts,
    UNIQUE (owner_id,bundle_id)
);
CREATE INDEX upload_sessions_expiry ON upload_sessions (expires_at) WHERE receipt_id IS NULL;
CREATE TABLE upload_session_blobs (
    upload_id uuid NOT NULL REFERENCES upload_sessions ON DELETE CASCADE,
    sha256 text NOT NULL CHECK (sha256 ~ '^[0-9a-f]{64}$'),
    claim jsonb NOT NULL,
    verified_sha256 text REFERENCES blobs,
    PRIMARY KEY (upload_id,sha256),
    CHECK (verified_sha256 IS NULL OR verified_sha256 = sha256)
);
CREATE INDEX upload_session_blobs_verified ON upload_session_blobs (verified_sha256);
CREATE TABLE receipt_blobs (
    receipt_id uuid NOT NULL REFERENCES receipts,
    sha256 text NOT NULL REFERENCES blobs,
    PRIMARY KEY (receipt_id,sha256)
);
CREATE INDEX receipt_blobs_blob ON receipt_blobs (sha256,receipt_id);

CREATE TABLE registry_catalog (
    kind text NOT NULL CHECK (kind IN ('feature','metric')),
    digest text NOT NULL,
    jcs bytea NOT NULL,
    payload jsonb NOT NULL,
    PRIMARY KEY (kind,digest)
);
ALTER TABLE dataset_releases ALTER COLUMN archive DROP NOT NULL;
ALTER TABLE dataset_releases ADD COLUMN file_sha256 text;
ALTER TABLE dataset_releases ADD CHECK ((archive IS NULL) <> (file_sha256 IS NULL));
"""


def upgrade():
    for statement in DDL.split(";"):
        if statement.strip():
            op.execute(statement)


def downgrade():
    raise RuntimeError("Restore the pre-upgrade backup into a separate database.")
