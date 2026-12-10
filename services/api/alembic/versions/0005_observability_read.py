"""Bind immutable observability objects to exact reviewed receipts."""

from alembic import op

revision = "0005"
down_revision = "0004"

DDL = """
ALTER TABLE public_summary ADD COLUMN visibility_epoch bigint NOT NULL DEFAULT 0;
CREATE TABLE observation_plans (
    experiment_id uuid PRIMARY KEY REFERENCES experiments,
    jcs bytea NOT NULL,
    payload jsonb NOT NULL,
    disclosure jsonb NOT NULL
);
CREATE TABLE feature_artifacts (
    id text PRIMARY KEY,
    instance_id text NOT NULL,
    registry text NOT NULL,
    status text NOT NULL,
    jcs bytea NOT NULL,
    payload jsonb NOT NULL
);
CREATE INDEX feature_artifacts_instance ON feature_artifacts (instance_id,registry,id);
CREATE TABLE experiment_features (
    experiment_id uuid NOT NULL,
    instance_id text NOT NULL,
    feature_id text REFERENCES feature_artifacts,
    status text NOT NULL,
    jcs bytea NOT NULL,
    payload jsonb NOT NULL,
    PRIMARY KEY (experiment_id,instance_id),
    FOREIGN KEY (experiment_id,instance_id) REFERENCES experiment_instances
);
CREATE TABLE run_profiles (
    id uuid PRIMARY KEY,
    experiment_id uuid NOT NULL,
    run_id uuid NOT NULL,
    public_id uuid NOT NULL REFERENCES observations,
    digest text NOT NULL,
    registry text NOT NULL,
    coverage text NOT NULL,
    jcs bytea NOT NULL,
    payload jsonb NOT NULL,
    UNIQUE (experiment_id,run_id),
    FOREIGN KEY (experiment_id,run_id) REFERENCES runs
);
CREATE INDEX run_profiles_public ON run_profiles (public_id,coverage,id);
CREATE TABLE observation_chunks (
    profile_id uuid NOT NULL REFERENCES run_profiles,
    stream text NOT NULL,
    first_seq bigint NOT NULL,
    last_seq bigint NOT NULL,
    first_ns bigint NOT NULL,
    last_ns bigint NOT NULL,
    sha256 text NOT NULL REFERENCES blobs,
    reference jsonb NOT NULL,
    PRIMARY KEY (profile_id,stream,first_seq)
);
CREATE INDEX observation_chunks_window ON observation_chunks (profile_id,stream,last_ns,first_ns);
CREATE TABLE run_summary_v2 (
    profile_id uuid NOT NULL REFERENCES run_profiles,
    version text NOT NULL,
    first_incumbent_ns bigint,
    first_target_ns bigint,
    search_nodes bigint,
    lp_iterations bigint,
    presolve_ns bigint,
    root_ns bigint,
    payload jsonb NOT NULL,
    PRIMARY KEY (profile_id,version)
);
CREATE TABLE receipt_profiles (
    receipt_id uuid NOT NULL REFERENCES receipts,
    profile_id uuid NOT NULL REFERENCES run_profiles,
    PRIMARY KEY (receipt_id,profile_id)
);
CREATE INDEX receipt_profiles_public ON receipt_profiles (profile_id,receipt_id);
CREATE TABLE receipt_features (
    receipt_id uuid NOT NULL REFERENCES receipts,
    experiment_id uuid NOT NULL,
    instance_id text NOT NULL,
    PRIMARY KEY (receipt_id,experiment_id,instance_id),
    FOREIGN KEY (experiment_id,instance_id) REFERENCES experiment_features
);
CREATE INDEX receipt_features_public ON receipt_features (instance_id,experiment_id,receipt_id);

CREATE TABLE public_profile_rows (
    profile_id uuid PRIMARY KEY REFERENCES run_profiles,
    receipt_id uuid NOT NULL REFERENCES receipts,
    bundle_id text NOT NULL REFERENCES bundles,
    activated_at timestamptz NOT NULL,
    feature_id text REFERENCES feature_artifacts,
    feature_status text
);

CREATE VIEW approved_profile_receipts AS
    SELECT m.profile_id, r.id AS receipt_id, r.bundle_id, r.experiment_id, r.published_at, r.attribution
    FROM receipt_profiles m JOIN receipts r ON r.id = m.receipt_id
    JOIN run_profiles p ON p.id = m.profile_id AND p.experiment_id = r.experiment_id
    WHERE r.state = 'published';
CREATE VIEW approved_feature_receipts AS
    SELECT m.instance_id, m.experiment_id, f.feature_id, f.status, r.id AS receipt_id,
           r.bundle_id, r.published_at, r.attribution
    FROM receipt_features m JOIN receipts r ON r.id = m.receipt_id AND r.experiment_id = m.experiment_id
    JOIN experiment_features f ON f.experiment_id = m.experiment_id AND f.instance_id = m.instance_id
    WHERE r.state = 'published';

CREATE VIEW public_instances AS
    SELECT i.*, 'registered' AS evidence
    FROM catalog_instances i WHERE EXISTS (SELECT 1 FROM catalog_entries c WHERE c.instance_id = i.id)
    UNION ALL
    SELECT d.instance_id, min(d.payload->>'name'),
        CASE WHEN min((d.payload->>'uncompressed_bytes')::bigint)
                = max((d.payload->>'uncompressed_bytes')::bigint)
             THEN min((d.payload->>'uncompressed_bytes')::bigint) END,
        CASE WHEN count(DISTINCT d.payload->>'uncompressed_bytes') > 1
             THEN 'conflicting_declarations' ELSE 'contributor_reported' END
    FROM experiment_instances d
    WHERE EXISTS (SELECT 1 FROM receipts r WHERE r.experiment_id = d.experiment_id AND r.state = 'published')
    AND NOT EXISTS (SELECT 1 FROM catalog_entries c WHERE c.instance_id = d.instance_id)
    GROUP BY d.instance_id;
"""


def upgrade():
    for statement in DDL.split(";"):
        if statement.strip():
            op.execute(statement)


def downgrade():
    raise RuntimeError("Restore the pre-upgrade backup into a separate database.")
