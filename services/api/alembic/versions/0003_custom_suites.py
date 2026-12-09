"""Track published custom suite membership without exposing pending submissions."""

from alembic import op

revision = "0003"
down_revision = "0002"


def upgrade():
    op.execute("""
        ALTER TABLE experiments ADD COLUMN custom_suite_id text
        GENERATED ALWAYS AS ('community-' || substr(payload#>>'{custom_suite,manifest_digest}', 8)) STORED
    """)
    op.execute("CREATE INDEX experiments_custom_suite ON experiments (custom_suite_id, id)")
    op.execute("CREATE INDEX experiment_instances_catalog ON experiment_instances (instance_id, experiment_id)")
    op.execute("""
        CREATE VIEW public_catalog_entries AS
        SELECT suite, suite AS label, version, manifest_digest, name, instance_id, source
        FROM catalog_entries
        UNION ALL
        SELECT e.custom_suite_id AS suite, e.payload#>>'{custom_suite,name}' AS label,
               1 AS version, e.payload#>>'{custom_suite,manifest_digest}' AS manifest_digest,
               i.payload->>'name' AS name, i.instance_id, '/experiments/' || e.id::text AS source
        FROM experiment_instances i JOIN experiments e ON e.id = i.experiment_id
        WHERE e.custom_suite_id IS NOT NULL AND EXISTS (
            SELECT 1 FROM receipts r WHERE r.experiment_id = e.id AND r.state = 'published'
        )
    """)


def downgrade():
    op.execute("DROP VIEW public_catalog_entries")
    op.drop_index("experiment_instances_catalog", table_name="experiment_instances")
    op.drop_index("experiments_custom_suite", table_name="experiments")
    op.drop_column("experiments", "custom_suite_id")
