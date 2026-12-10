import hashlib
import re
from datetime import UTC, datetime
from pathlib import Path
from tempfile import TemporaryDirectory
from zipfile import ZIP_DEFLATED, ZipFile

from fastapi import APIRouter, Request

from miprism_web.assessment import TARGET
from miprism_web.db import json_text, many, one, query, wire_time
from miprism_web.downloads import stream_file
from miprism_web.errors import Problem, missing
from miprism_web.explorer import attachment
from miprism_web.moderation import visibility_lock
from miprism_web.settings import ASSESSMENT, LICENSE, POLICY

router = APIRouter(prefix="/api/v1")
VERSION = re.compile(r"[a-z0-9][a-z0-9._-]{0,79}")

TABLES = {
    "experiments": """
        SELECT e.id::text AS id, e.payload AS payload FROM experiments e
        WHERE EXISTS (SELECT 1 FROM receipts r WHERE r.experiment_id = e.id AND r.state = 'published')
        ORDER BY e.id
    """,
    "instances": """
        SELECT DISTINCT t.instance_id AS id, to_jsonb(i) AS payload FROM tasks t
        JOIN public_instances i ON i.id = t.instance_id
        WHERE EXISTS (SELECT 1 FROM receipts r WHERE r.experiment_id = t.experiment_id AND r.state = 'published')
        ORDER BY id
    """,
    "instance_declarations": """
        SELECT concat(i.experiment_id, '/', i.instance_id) AS id, i.payload
        FROM experiment_instances i
        WHERE EXISTS (SELECT 1 FROM receipts r WHERE r.experiment_id = i.experiment_id AND r.state = 'published')
        ORDER BY id
    """,
    "configurations": """
        SELECT c.id, c.payload FROM configurations c
        WHERE EXISTS (SELECT 1 FROM tasks t JOIN receipts r ON r.experiment_id = t.experiment_id
                      WHERE t.config_id = c.id AND r.state = 'published')
        ORDER BY c.id
    """,
    "tasks": """
        SELECT concat(t.experiment_id, '/', t.task_id) AS id, t.payload FROM tasks t
        WHERE EXISTS (SELECT 1 FROM receipts r WHERE r.experiment_id = t.experiment_id AND r.state = 'published')
        ORDER BY t.experiment_id, t.task_id
    """,
    "environments": """
        SELECT concat(e.experiment_id, '/', e.environment_id) AS id, e.payload FROM environments e
        WHERE EXISTS (SELECT 1 FROM public_rows p JOIN runs r USING (experiment_id, run_id)
                     WHERE p.experiment_id = e.experiment_id AND r.environment_id = e.environment_id)
        ORDER BY id
    """,
    "runs": """
        SELECT DISTINCT ON (p.observation_id) p.observation_id::text AS id,
            jsonb_build_object('experiment_id', r.experiment_id, 'run', r.payload) AS payload
        FROM public_rows p JOIN runs r USING (experiment_id, run_id)
        ORDER BY p.observation_id, p.experiment_id
    """,
    "assessments": """
        SELECT a.observation_id::text AS id, a.payload FROM assessments a
        WHERE a.version = :assessment AND a.target = :target
        AND EXISTS (SELECT 1 FROM public_rows p WHERE p.observation_id = a.observation_id)
        ORDER BY a.observation_id
    """,
    "provenance": """
        SELECT concat(r.experiment_id, '/', r.bundle_id) AS id,
            jsonb_build_object('experiment_id', r.experiment_id, 'bundle_id', r.bundle_id,
                'protocol_version', a.manifest->>'protocol_version',
                'published_at', r.published_at, 'attribution', r.attribution,
                'observations', (SELECT jsonb_agg(rr.observation_id ORDER BY rr.task_id, rr.attempt_no)
                   FROM bundle_runs b JOIN runs rr USING (experiment_id, run_id)
                   WHERE b.receipt_id = r.id))
            AS payload FROM receipts r JOIN bundles a USING (bundle_id) WHERE r.state = 'published'
        ORDER BY id
    """,
}

DATA_DICTIONARY = """# miprism community dataset

Every JSONL record contains id and payload. In each Parquet table, id is a string key
and payload_json contains the equivalent JSON object. This preserves heterogeneous
MBP objects and nullable fields. Use the MBP schema for original object definitions.

Experiments use a server experiment ID. Task, environment and instance declaration IDs
begin with that experiment ID. Configurations and catalog instances use MBP content IDs.
Runs and assessments use stable observation IDs. Runs are deduplicated by identical
experiment, plan, task, configuration, environment and Run contents. Independent repeats
have distinct identities. Each provenance record identifies the approved Bundle, its
attribution and each observation it contains. Experiment records include complete plans.

Seconds and bytes are in the units named in the protocol. Finite Gap values are fractions.
Target evidence and original solver status retain their respective meanings. Cite the
dataset version, Bundle IDs and authors listed in provenance, link the license, and
indicate changes when redistributing. The website publishes withdrawal notices for
affected versions.
"""


def file_hash(path: Path) -> str:
    with path.open("rb") as handle:
        return hashlib.file_digest(handle, "sha256").hexdigest()


def write_table(db, directory, name, sql):
    import pyarrow as pa
    import pyarrow.parquet as pq

    shape = pa.schema([("id", pa.string()), ("payload_json", pa.string())])
    counter = 0
    result = query(db, sql, assessment=ASSESSMENT, target=TARGET).mappings()
    with (
        (directory / f"{name}.jsonl").open("w", encoding="utf-8") as lines,
        pq.ParquetWriter(directory / f"{name}.parquet", shape, compression="zstd") as parquet,
    ):
        for batch in result.partitions(2048):
            payloads = [json_text(row["payload"]) for row in batch]
            parquet.write_table(pa.Table.from_arrays([
                pa.array([row["id"] for row in batch]), pa.array(payloads),
            ], schema=shape))
            for row, payload in zip(batch, payloads, strict=True):
                lines.write('{"id":' + json_text(row["id"]) + ',"payload":' + payload + "}\n")
            counter += len(batch)
    return counter


def create(engine, version):
    from importlib.resources import files

    if not VERSION.fullmatch(version):
        raise ValueError("Use a lowercase dataset version containing letters, digits, dots or hyphens.")
    with TemporaryDirectory(prefix="miprism-release-") as scratch, engine.begin() as db:
        visibility_lock(db, shared=True)
        if one(db, "SELECT version FROM dataset_releases WHERE version = :version", version=version):
            raise ValueError("Dataset version already exists.")
        sources = many(db, "SELECT id FROM receipts WHERE state = 'published' ORDER BY id")
        if not sources:
            raise ValueError("Publish at least one reviewed snapshot before creating a release.")
        protocols = [row["version"] for row in many(db, """
            SELECT DISTINCT a.manifest->>'protocol_version' AS version
            FROM receipts r JOIN bundles a USING (bundle_id)
            WHERE r.state = 'published' ORDER BY version
        """)]
        directory = Path(scratch) / "contents"
        directory.mkdir()
        counts = {name: write_table(db, directory, name, sql) for name, sql in TABLES.items()}
        (directory / "README.md").write_text(DATA_DICTIONARY, encoding="utf-8")
        (directory / "mbp.schema.json").write_bytes(
            files("miprism").joinpath("protocol", "schemas", "1.0", "mbp.schema.json").read_bytes()
        )
        if "1.1" in protocols:
            (directory / "mbp-1.1.schema.json").write_bytes(
                files("miprism").joinpath("protocol", "schemas", "1.1", "mbp.schema.json").read_bytes()
            )
        metadata = {
            "version": version, "generated_at": wire_time(datetime.now(UTC)), "protocol_version": protocols[-1],
            "protocol_versions": protocols,
            "assessment_version": ASSESSMENT, "consent_version": POLICY, "license": LICENSE,
            "counts": counts, "files": {path.name: file_hash(path) for path in sorted(directory.iterdir())},
        }
        (directory / "manifest.json").write_text(json_text(metadata) + "\n", encoding="utf-8")
        archive = Path(scratch) / "archive.zip"
        with ZipFile(archive, "w", ZIP_DEFLATED, compresslevel=3) as package:
            for path in sorted(directory.iterdir()):
                package.write(path, path.name)
        metadata["archive_sha256"] = file_hash(archive)
        query(db, """
            INSERT INTO dataset_releases (version, meta, archive)
            VALUES (:version, CAST(:meta AS jsonb), :archive)
        """, version=version, meta=json_text(metadata), archive=archive.read_bytes())
        query(db, """
            INSERT INTO dataset_sources (version, receipt_id)
            SELECT :version, unnest(CAST(:ids AS uuid[]))
        """, version=version, ids=[row["id"] for row in sources])
    return metadata


@router.get("/datasets")
def datasets(request: Request):
    with request.app.state.engine.connect() as db:
        rows = many(db, "SELECT meta, withdrawn_at FROM dataset_releases ORDER BY created_at DESC")
    return {"items": [{**row["meta"], "withdrawn_at": row["withdrawn_at"]} for row in rows]}


@router.get("/datasets/{version}")
def manifest(request: Request, version: str):
    with request.app.state.engine.connect() as db:
        row = one(db, """
            SELECT meta, withdrawn_at FROM dataset_releases WHERE version = :version
        """, version=version)
    if row is None:
        raise missing()
    return {**row["meta"], "withdrawn_at": row["withdrawn_at"]}


@router.get("/datasets/{version}/download")
def download(request: Request, version: str):
    with request.app.state.engine.connect() as db:
        row = one(db, """
            SELECT archive, file_sha256, (meta->>'archive_bytes')::bigint AS size,
                meta->>'archive_sha256' AS sha256, withdrawn_at
            FROM dataset_releases WHERE version = :version
        """, version=version)
    if row is None:
        raise missing()
    if row["withdrawn_at"] is not None:
        raise Problem(410, "dataset_withdrawn", "This dataset version has been withdrawn.")
    if row["file_sha256"]:
        return stream_file(request.app.state.storage, "release", row["file_sha256"], row["size"],
                           f"miprism-community-{version}.zip", row["sha256"])
    return attachment(row["archive"], f"miprism-community-{version}.zip",
                      **{"X-Archive-SHA256": row["sha256"]})
