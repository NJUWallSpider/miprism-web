"""Generate streamable, typed research releases from a frozen publication snapshot."""

import hashlib
import json
from datetime import UTC, datetime
from importlib.resources import files
from itertools import chain, islice
from pathlib import Path
from zipfile import ZIP_STORED, ZipFile

import pyarrow as pa
import pyarrow.parquet as pq
from miprism.protocol.registries import FEATURE_FIELDS, METRIC_FIELDS

from miprism_web.blob_store import VERSION
from miprism_web.db import json_text, many, one, query, wire_time
from miprism_web.ingest import lock
from miprism_web.moderation import visibility_lock
from miprism_web.settings import ASSESSMENT, LICENSE, POLICY
from miprism_web.storage_ops import storage_lock
from miprism_web.streams import decode

STR, INT, NUM, BOOL = pa.string(), pa.int64(), pa.float64(), pa.bool_()
TIME = pa.timestamp("ms", tz="UTC")
TYPES = {"uint": INT, "int": INT, "number": NUM, "nonnegative": NUM, "fraction": NUM,
         "seconds": NUM, "bool": BOOL, "boolean": BOOL, "enum": STR, "string": STR}


def columns(types, *names):
    return [(name, types) for name in names]


def registered_fields(registry):
    fields = []
    for key, spec in sorted(registry.items()):
        if spec["type"] == "extended":
            fields.extend(((key + "_kind", STR), (key + "_value", NUM)))
        else:
            fields.append((key, TYPES.get(spec["type"], STR)))
    return fields


def extract_fields(values, registry):
    result = {}
    for key, value in values.items():
        spec = registry.get(key)
        if not spec or value is None:
            continue
        if spec["type"] == "extended":
            result[key + "_kind"] = value["kind"]
            result[key + "_value"] = value.get("value")
        elif TYPES.get(spec["type"], STR) == STR:
            result[key] = str(value)
        else:
            result[key] = value
    return result


def digest(path):
    with path.open("rb") as handle:
        return hashlib.file_digest(handle, "sha256").hexdigest()


def rows(db, statement, **parameters):
    with query(db.execution_options(yield_per=1024), statement, **parameters) as result:
        yield from result.mappings()


def write_table(path, schema, source, *, jsonl=False):
    path.parent.mkdir(parents=True, exist_ok=True)
    count = 0
    batch = []
    with pq.ParquetWriter(path, pa.schema(schema), compression="zstd") as writer:
        for item in source:
            batch.append(dict(item))
            if len(batch) == 4096:
                writer.write_table(pa.Table.from_pylist(batch, schema=writer.schema))
                count += len(batch)
                batch.clear()
        if batch:
            writer.write_table(pa.Table.from_pylist(batch, schema=writer.schema))
            count += len(batch)
    if jsonl:
        with path.with_suffix(".jsonl").open("w", encoding="utf-8") as sidecar:
            for page in pq.ParquetFile(path).iter_batches(batch_size=4096):
                for item in page.to_pylist():
                    sidecar.write(json_text({key: wire_time(value) if isinstance(value, datetime) else value
                                             for key, value in item.items()}) + "\n")
    return count


PARQUET_L0 = [
    *columns(STR, "public_id", "experiment_id", "run_id", "instance_id", "config_id", "environment_id",
             "solver", "solver_version", "solver_build", "status", "outcome", "evidence", "assessment_version"),
    *columns(INT, "task_id", "seed", "threads", "repetition", "attempt_no", "peak_memory_bytes"),
    *columns(NUM, "wall_time_s", "cpu_time_s", "limit_s", "wall_limit_s"),
    *columns(STR, "primal_kind", "dual_kind", "gap_kind"),
    *columns(NUM, "primal_value", "dual_value", "gap_value"),
    ("reported_target_met", BOOL), ("published_at", TIME),
]
RUN_ROWS = """
    SELECT DISTINCT ON (p.observation_id)
        p.observation_id::text AS public_id,p.experiment_id::text AS experiment_id,p.run_id::text AS run_id,
        p.instance_id,p.config_id,r.environment_id::text AS environment_id,p.solver,p.solver_version,
        c.payload#>>'{solver,build_id}' AS solver_build,p.status,
        r.payload#>>'{execution,outcome}' AS outcome,r.payload#>>'{result,evidence}' AS evidence,
        :assessment AS assessment_version,p.task_id,p.seed,p.threads,t.repetition,p.attempt_no,
        p.peak_bytes AS peak_memory_bytes,p.wall AS wall_time_s,
        (r.payload#>>'{measurement,cpu_time_s}')::float8 AS cpu_time_s, p.time_limit AS limit_s,p.wall_limit AS wall_limit_s,
        r.payload#>>'{result,primal_bound,kind}' AS primal_kind,r.payload#>>'{result,dual_bound,kind}' AS dual_kind,p.gap_kind,
        (r.payload#>>'{result,primal_bound,value}')::float8 AS primal_value,
        (r.payload#>>'{result,dual_bound,value}')::float8 AS dual_value,
        p.gap_value,p.target_met AS reported_target_met,p.published_at
    FROM public_rows p JOIN runs r USING (experiment_id,run_id)
    JOIN tasks t ON t.experiment_id = p.experiment_id AND t.task_id = p.task_id
    JOIN configurations c ON c.id = p.config_id ORDER BY p.observation_id,p.experiment_id
"""
PROFILE_ROWS = """
    WITH chosen_grants AS (
        SELECT DISTINCT ON (p.id) p.id AS profile_id,p.public_id,p.experiment_id,p.run_id,p.registry,p.coverage,
            p.payload, p.digest, af.feature_id, a.published_at, q.payload AS quality
        FROM run_profiles p JOIN approved_profile_receipts a ON a.profile_id = p.id
        JOIN runs r ON r.experiment_id = p.experiment_id AND r.run_id = p.run_id
        JOIN tasks t ON t.experiment_id = r.experiment_id AND t.task_id = r.task_id
        LEFT JOIN approved_feature_receipts af ON af.receipt_id = a.receipt_id AND af.instance_id = t.instance_id
        LEFT JOIN run_summary_v2 q ON q.profile_id = p.id AND q.version = 'quality-v2'
        ORDER BY p.id,a.published_at DESC,a.receipt_id
    ) SELECT *,row_number() OVER (PARTITION BY public_id ORDER BY
        CASE coverage WHEN 'complete' THEN 5 WHEN 'partial' THEN 4 WHEN 'unavailable' THEN 3
             WHEN 'not_collected' THEN 2 ELSE 1 END DESC,published_at DESC,profile_id) = 1 AS preferred
    FROM chosen_grants ORDER BY profile_id
"""
PROFILE_SCHEMA = [
    *columns(STR, "profile_id", "public_id", "experiment_id", "run_id", "feature_id", "registry_digest",
             "profile", "coverage", "coverage_reason", "clock", "profile_digest", "mode", "sources_json",
             "scopes_json", "streams_json", "time_to_target", "missing_reasons"),
    *columns(INT, "solve_start_ns", "first_incumbent_ns", "first_target_ns", "progress_coverage_end_ns"),
    *columns(BOOL, "is_default_public_profile", "reported_gap_target_met", "reported_problem_resolved"),
]
PHASE_SCHEMA = [
    *columns(STR, "profile_id", "phase", "scope", "source", "boundary_quality", "missing_reasons"),
    *columns(INT, "ordinal", "epoch", "span_id", "start_elapsed_ns", "end_elapsed_ns"),
    ("duration_s", NUM), *registered_fields(METRIC_FIELDS),
]
FEATURE_SCHEMA = [
    *columns(STR, "feature_id", "instance_id", "spec", "registry_digest", "config_id", "reader",
             "reader_version", "reader_build", "status", "reason", "approximation", "missing_reasons"),
    ("extracted_at", TIME), *columns(NUM, "wall_time_s", "cpu_time_s"), ("peak_memory_bytes", INT),
    *registered_fields(FEATURE_FIELDS),
]
EVENT_SCHEMA = [
    *columns(STR, "profile_id", "public_id", "run_id", "stream", "registry_digest", "clock",
             "event", "phase", "source", "scope", "precision", "warning"),
    *columns(INT, "seq", "elapsed_ns", "epoch", "span_id"),
    ("solver_elapsed_s", NUM), *registered_fields(METRIC_FIELDS),
]


def profiles(db):
    for row in rows(db, PROFILE_ROWS):
        item, quality = row["payload"], row["quality"] or {}
        yield {**quality, **{key: str(row[key]) for key in ("profile_id", "public_id", "experiment_id", "run_id")},
               "feature_id": row["feature_id"], "profile_digest": row["digest"], "coverage": row["coverage"],
               "profile": item["profile"], "coverage_reason": item["coverage_reason"], "clock": item["clock"],
               "registry_digest": row["registry"], "solve_start_ns": item["solve_start_elapsed_ns"],
               "streams_json": json_text([{k: v for k, v in stream.items() if k != "chunks"} for stream in item["streams"]]),
               "sources_json": json_text(quality.get("sources", [])), "scopes_json": json_text(quality.get("scopes", [])),
               "missing_reasons": json_text(item["missing_reasons"]), "is_default_public_profile": row["preferred"]}


def phases(db):
    for row in rows(db, PROFILE_ROWS):
        for index, phase in enumerate(row["payload"]["phase_summaries"]):
            yield {**phase, **extract_fields(phase["metrics"], METRIC_FIELDS),
                   "profile_id": str(row["profile_id"]), "ordinal": index,
                   "missing_reasons": json_text(phase["missing_reasons"])}


ARTIFACTS = """
    SELECT f.payload FROM feature_artifacts f
    WHERE EXISTS (SELECT 1 FROM approved_feature_receipts a WHERE a.feature_id = f.id) ORDER BY f.id
"""


def features(db):
    for row in rows(db, ARTIFACTS):
        item = row["payload"]
        reader = item["reader"]
        yield {**item, **item["measurement"], **extract_fields(item["features"], FEATURE_FIELDS),
               "reader": reader["name"], "reader_version": reader["version"], "reader_build": reader["build_id"],
               "extracted_at": datetime.fromisoformat(item["extracted_at"]),
               "approximation": json_text(item["approximation"]), "missing_reasons": json_text(item["missing_reasons"])}


def distributions(db):
    for row in rows(db, ARTIFACTS):
        item = row["payload"]
        for key, values in item["distributions"].items():
            edges = values["edges"]
            for index, count in enumerate(values["counts"]):
                yield {"feature_id": item["feature_id"], "key": key, "bin": index, "edge": edges[index],
                       "next_edge": edges[index + 1] if index + 1 < len(edges) else None,
                       "count": count, "overflow": False}
            if values["overflow"]:
                yield {"feature_id": item["feature_id"], "key": key, "bin": -1, "edge": None,
                       "next_edge": edges[0], "count": values["overflow"], "overflow": True}


def events(db, store, stream, registry):
    for row in rows(db, """
        SELECT c.*, b.expanded_bytes,b.stored_bytes,p.public_id,p.run_id,p.registry,p.payload
        FROM observation_chunks c JOIN blobs b USING (sha256) JOIN run_profiles p ON p.id = c.profile_id
        WHERE c.stream = :stream AND p.registry = :registry
            AND EXISTS (SELECT 1 FROM approved_profile_receipts a WHERE a.profile_id = p.id)
        ORDER BY c.profile_id,c.first_seq
    """, stream=stream, registry=registry):
        clock = next(item["clock"] for item in row["payload"]["streams"] if item["kind"] == stream)
        for line in decode(store, row).splitlines():
            event = json.loads(line)
            yield {**event, **extract_fields(event["metrics"], METRIC_FIELDS), "profile_id": str(row["profile_id"]),
                   "public_id": str(row["public_id"]), "clock": clock, "registry_digest": registry}


def dimensions(db, tables, name, fields):
    for row in rows(db, tables[name]):
        payload = row["payload"]
        document = {"id": row["id"], "payload_json": json_text(payload)}
        for key, _, path in fields:
            value = payload
            for level in path.split("."):
                value = value.get(level) if isinstance(value, dict) else None
            document[key] = value
        yield document


DIMENSIONS = {
    "experiments": [("client_experiment_id", STR, "experiment_id"), ("label", STR, "label"),
                    ("planned_tasks", INT, "task_count"), ("runner_version", STR, "producer.version")],
    "instances": [("name", STR, "name"), ("uncompressed_bytes", INT, "uncompressed_bytes"),
                  ("identity_evidence", STR, "evidence")],
    "configurations": [("solver", STR, "solver.name"), ("solver_version", STR, "solver.version"),
                       ("solver_build", STR, "solver.build_id"), ("threads", INT, "request.threads"),
                       ("seed", INT, "request.seed"), ("time_limit_s", NUM, "request.solver_time_limit_s")],
    "environments": [("cpu_model", STR, "cpu_model"), ("architecture", STR, "architecture"), ("os", STR, "os"),
                     ("memory_total_bytes", INT, "memory_total_bytes"),
                     ("available_physical_cores", INT, "available_physical_cores")],
}


def write_release(db, store, contents):
    from miprism_web.datasets import TABLES

    counts = {}

    def write(name, schema, data, *, jsonl=False):
        counts[name] = write_table(contents / (name + ".parquet"), schema, data, jsonl=jsonl)

    write("benchmark_runs", PARQUET_L0, rows(db, RUN_ROWS, assessment=ASSESSMENT), jsonl=True)
    write("primary_runs", PARQUET_L0, (r for r in rows(db, RUN_ROWS, assessment=ASSESSMENT) if r["attempt_no"] == 1))
    write("run_profiles", PROFILE_SCHEMA, profiles(db), jsonl=True)
    write("phase_statistics", PHASE_SCHEMA, phases(db))
    write("model_features", FEATURE_SCHEMA, features(db))
    write("feature_distributions", [*columns(STR, "feature_id", "key"),
          *columns(INT, "bin", "edge", "next_edge", "count"), ("overflow", BOOL)], distributions(db))
    write("feature_bindings", [*columns(STR, "experiment_id", "instance_id", "feature_id", "status", "receipt_id", "bundle_id")],
          rows(db, """
              SELECT experiment_id::text,instance_id,feature_id,status,receipt_id::text,bundle_id
              FROM approved_feature_receipts ORDER BY experiment_id,instance_id,receipt_id
          """))
    write("tasks", [*columns(STR, "experiment_id", "instance_id", "config_id"), *columns(INT, "task_id", "repetition")],
          rows(db, """
              SELECT t.experiment_id::text,t.instance_id,t.config_id,t.task_id,t.repetition FROM tasks t
              WHERE EXISTS(SELECT 1 FROM receipts r WHERE r.experiment_id = t.experiment_id AND r.state = 'published')
              ORDER BY t.experiment_id,t.task_id
          """))
    for name, fields in DIMENSIONS.items():
        write(name, [*columns(STR, "id", "payload_json"), *((key, kind) for key, kind, _ in fields)],
              dimensions(db, TABLES, name, fields), jsonl=True)
    write("provenance", [*columns(STR, "receipt_id", "experiment_id", "bundle_id", "attribution", "consent_version",
                                 "protocol_version", "profile_id", "public_id"), ("published_at", TIME)],
          rows(db, """
            SELECT r.id::text AS receipt_id,r.experiment_id::text,r.bundle_id,r.attribution,
                r.consent_version,b.protocol_version,r.published_at,p.profile_id::text,
                run.observation_id::text AS public_id
            FROM receipts r JOIN bundles b USING (bundle_id) JOIN bundle_runs m ON m.receipt_id = r.id
            JOIN runs run ON run.experiment_id = m.experiment_id AND run.run_id = m.run_id
            LEFT JOIN receipt_profiles p ON p.receipt_id = r.id AND EXISTS (
                SELECT 1 FROM run_profiles rp WHERE rp.id = p.profile_id AND rp.run_id = run.run_id
            )
            WHERE r.state = 'published' ORDER BY r.id,run.run_id
          """), jsonl=True)
    registries = many(db, "SELECT kind,digest,jcs,payload FROM registry_catalog ORDER BY kind,digest")
    (contents / "registries").mkdir()
    for registry in registries:
        name = registry["kind"] + "-" + registry["digest"][7:]
        (contents / "registries" / (name + ".json")).write_bytes(registry["jcs"])
        if registry["kind"] == "metric":
            for stream in ("phases", "progress", "resources"):
                partition = f"optimization_trace/stream={stream}/registry={registry['digest'][7:]}"
                records = iter(events(db, store, stream, registry["digest"]))
                shard = 0
                while (first := next(records, None)) is not None:
                    write(partition + f"/part-{shard:05d}", EVENT_SCHEMA, chain((first,), islice(records, 524287)))
                    shard += 1
                if not shard:
                    write(partition + "/part-00000", EVENT_SCHEMA, ())
    return counts


def create(engine, store, version):
    if not VERSION.fullmatch(version):
        raise ValueError("Use a lowercase dataset version containing letters, digits, dots or hyphens.")
    with store.temporary() as name:
        contents = Path(name) / "files"
        contents.mkdir()
        with engine.connect().execution_options(isolation_level="REPEATABLE READ", postgresql_readonly=True) as db:
            source = {row["id"]: row["published_at"] for row in many(db, """
                SELECT id,published_at FROM receipts WHERE state = 'published' ORDER BY id
            """)}
            if not source:
                raise ValueError("Publish at least one reviewed snapshot before creating a release.")
            counts = write_release(db, store, contents)
            protocols = [row["protocol_version"] for row in many(db, """
                SELECT DISTINCT b.protocol_version FROM receipts r JOIN bundles b USING (bundle_id)
                WHERE r.state = 'published' ORDER BY b.protocol_version
            """)]
        protocol_root = files("miprism").joinpath("protocol", "schemas")
        for protocol in protocols:
            loc = contents / "schemas" / protocol
            loc.mkdir(parents=True)
            (loc / "mbp.schema.json").write_bytes(protocol_root.joinpath(protocol, "mbp.schema.json").read_bytes())
        (contents / "README.md").write_text(
            "# miprism research release\n\nJoin benchmark_runs to run_profiles by public_id, and "
            "run_profiles to model_features by feature_id. Use is_default_public_profile for one profile per run. "
            "Trace files preserve raw event sequence and availability time in elapsed_ns. "
            "Use one clock/source/scope/precision/epoch per comparison. Extended values have _kind and nullable "
            "_value columns. Review registries for units and semantics. L0 outcomes are solver reported. "
            "For time-to-target analysis see time_to_target and the observed time and coverage fields. "
            "Use features and prior events only for predictions at a chosen time. Split model families together. "
            "Cite the release and the contributors in provenance. License CC BY 4.0.\n", encoding="utf-8",
        )
        metadata = {
            "version": version, "generated_at": wire_time(datetime.now(UTC)), "protocol_version": protocols[-1],
            "protocol_versions": protocols, "assessment_version": ASSESSMENT, "quality_version": "quality-v2",
            "consent_version": POLICY, "license": LICENSE, "counts": counts, "format": "typed-parquet-v1",
            "files": {str(path.relative_to(contents)): digest(path) for path in sorted(contents.rglob("*")) if path.is_file()},
        }
        (contents / "manifest.json").write_text(json_text(metadata) + "\n", encoding="utf-8")
        archive = Path(name) / "dataset.zip"
        with ZipFile(archive, "w", ZIP_STORED) as output:
            for path in sorted(contents.rglob("*")):
                if path.is_file():
                    output.write(path, path.relative_to(contents))
        checksum = digest(archive)
        metadata["archive_sha256"] = checksum
        metadata["archive_bytes"] = archive.stat().st_size
        with engine.begin() as db:
            storage_lock(db, shared=True)
            visibility_lock(db, shared=True)
            lock(db, f"dataset:{version}")
            if one(db, "SELECT version FROM dataset_releases WHERE version = :version", version=version):
                raise ValueError("Dataset version already exists.")
            checked = {row["id"]: row["published_at"] for row in many(db, """
                SELECT id,published_at FROM receipts WHERE state = 'published' AND id = ANY(CAST(:ids AS uuid[]))
            """, ids=[str(key) for key in source])}
            if source != checked:
                raise ValueError("A cohort receipt changed during export. Generate the version again.")
            store.put("release", checksum, archive)
            query(db, """
                INSERT INTO dataset_releases (version,meta,file_sha256) VALUES (:version,CAST(:meta AS jsonb),:file)
            """, version=version, meta=json_text(metadata), file=checksum)
            query(db, """
                INSERT INTO dataset_sources (version,receipt_id) SELECT :version,unnest(CAST(:ids AS uuid[]))
            """, version=version, ids=[str(key) for key in source])
    return metadata
