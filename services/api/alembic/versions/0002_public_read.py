"""Match public keyset indexes to the sort and store exact publication totals."""

from alembic import op

revision = "0002"
down_revision = "0001"

PUBLISHED = {
    "public_rows_published": ("", ""),
    "public_rows_primary": ("", "WHERE attempt_no = 1"),
    "public_rows_instance": ("instance_id, ", ""),
    "public_rows_solver": ("solver, ", ""),
    "public_rows_cpu": ("cpu, ", ""),
    "public_rows_status": ("status, ", ""),
}


def replace_indexes(*, seek_order):
    order = "published_at DESC NULLS LAST, observation_id DESC" if seek_order else "published_at DESC, observation_id"
    for name, (prefix, where) in PUBLISHED.items():
        op.drop_index(name, table_name="public_rows")
        op.execute(f"CREATE INDEX {name} ON public_rows ({prefix}{order}) {where}")


def upgrade():
    replace_indexes(seek_order=True)
    op.execute("""
        CREATE TABLE public_summary (
            singleton boolean PRIMARY KEY DEFAULT true CHECK (singleton),
            published_runs bigint NOT NULL, experiments bigint NOT NULL,
            instances bigint NOT NULL, cpus bigint NOT NULL
        )
    """)
    op.execute("""
        INSERT INTO public_summary (published_runs, experiments, instances, cpus)
        SELECT count(DISTINCT observation_id), count(DISTINCT experiment_id),
            count(DISTINCT instance_id), count(DISTINCT cpu) FROM public_rows
    """)


def downgrade():
    op.drop_table("public_summary")
    replace_indexes(seek_order=False)
