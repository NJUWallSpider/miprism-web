import hashlib
from uuid import uuid4

from miprism.protocol.canonical import canonical, digest
from miprism.protocol.models import PAYLOADS, Run
from miprism.protocol.policy import POLICY_VERSION
from sqlalchemy.exc import IntegrityError

from miprism_web.assessment import TARGET, assess
from miprism_web.db import json_text, many, one, query, wire_time
from miprism_web.errors import Problem
from miprism_web.settings import ASSESSMENT, POLICY

# Definitions used by the bulk insert and comparison queries are internal SQL fragments.
INSTANCE = ("experiment_instances", "instance_id text", ("instance_id",))
TASK = ("tasks", "task_id bigint, instance_id text, config_id text, repetition bigint", ("task_id",))
ENV = ("environments", "environment_id uuid", ("environment_id",))
RUN = (
    "runs", "run_id uuid, task_id bigint, attempt_no bigint, environment_id uuid, observation_id uuid",
    ("run_id",),
)
CONFIG = ("configurations", "id text", ("id",))


def conflict() -> Problem:
    return Problem(409, "immutable_conflict", "This snapshot conflicts with the existing experiment.")


def store_objects(db, definition, rows, experiment=None):
    if not rows:
        return
    table, declaration, keys = definition
    columns = [item.split()[0] for item in declaration.split(", ")]
    scope_column = "experiment_id, " if experiment else ""
    scope_value = "CAST(:experiment AS uuid), " if experiment else ""
    source = f"jsonb_to_recordset(CAST(:rows AS jsonb)) AS x({declaration}, jcs text)"
    equality = " AND ".join(f"x.{key} = y.{key}" for key in keys)
    if experiment:
        equality += " AND y.experiment_id = :experiment"
    parameters = {"rows": json_text(rows), "experiment": experiment}
    query(db, f"""
        INSERT INTO {table} ({scope_column}{", ".join(columns)}, jcs, payload)
        SELECT {scope_value}{", ".join("x." + name for name in columns)},
            convert_to(x.jcs, 'UTF8'), CAST(x.jcs AS jsonb)
        FROM {source}
        ORDER BY {", ".join("x." + key for key in keys)}
        ON CONFLICT DO NOTHING
    """, **parameters)
    mismatch = query(db, f"""
        SELECT EXISTS (
            SELECT 1 FROM {source} LEFT JOIN {table} y ON {equality}
            WHERE y.jcs IS DISTINCT FROM convert_to(x.jcs, 'UTF8')
        )
    """, **parameters).scalar_one()
    if mismatch:
        raise conflict()


def snapshot_runs(db, experiment, projection, plan):
    objects = projection["runs"]
    environments = {row["environment_id"]: row for row in projection["environments"]}
    configurations = {row["config_id"]: row for row in projection["configurations"]}
    tasks = {row["task_id"]: row for row in projection["tasks"]}
    observations = []
    by_run = {}
    for run in objects:
        task = tasks[run["task_id"]]
        identity = digest(canonical({
            "experiment_id": projection["experiment"]["experiment_id"], "plan_digest": plan,
            "task": task, "configuration": configurations[task["config_id"]],
            "environment": environments[run["environment_id"]], "run": run,
        }))
        assessment = assess(Run.model_validate(run))
        observations.append({"id": str(uuid4()), "digest": identity, "assessment": assessment})
        by_run[run["run_id"]] = identity
    encoded = json_text(observations)
    query(db, """
        INSERT INTO observations (id, digest)
        SELECT x.id, x.digest FROM jsonb_to_recordset(CAST(:rows AS jsonb)) AS x(id uuid, digest text)
        ORDER BY x.digest ON CONFLICT (digest) DO NOTHING
    """, rows=encoded)
    identities = {
        row["digest"]: str(row["id"])
        for row in many(db, """
            SELECT digest, id FROM observations WHERE digest = ANY(CAST(:keys AS text[]))
        """, keys=list(by_run.values()))
    }
    query(db, """
        INSERT INTO assessments (observation_id, version, target, payload)
        SELECT o.id, :version, :target, x.assessment
        FROM jsonb_to_recordset(CAST(:rows AS jsonb)) AS x(digest text, assessment jsonb)
        JOIN observations o ON o.digest = x.digest
        ORDER BY o.id ON CONFLICT DO NOTHING
    """, rows=encoded, version=ASSESSMENT, target=TARGET)
    store_objects(db, RUN, [{
        "run_id": run["run_id"], "task_id": run["task_id"], "attempt_no": run["attempt_no"],
        "environment_id": run["environment_id"], "observation_id": identities[by_run[run["run_id"]]],
        "jcs": canonical(run).decode(),
    } for run in objects], experiment)


def store_plan(db, experiment, projection):
    store_objects(db, CONFIG, [
        {"id": row["config_id"], "jcs": canonical(row).decode()}
        for row in projection["configurations"]
    ])
    store_objects(db, INSTANCE, [
        {"instance_id": row["instance_id"], "jcs": canonical(row).decode()}
        for row in projection["instances"]
    ], experiment)
    store_objects(db, TASK, [{**row, "jcs": canonical(row).decode()}
                             for row in projection["tasks"]], experiment)


def receipt_document(row, origin):
    result = {
        "bundle_id": row["bundle_id"], "experiment_id": str(row["client_id"]),
        "receipt_id": str(row["id"]), "received_at": wire_time(row["received_at"]),
        "publication_state": row["state"],
        "accepted": {name: row[name] for name in ("tasks", "runs", "environments")},
        "experiment_url": None,
    }
    if row["state"] == "published":
        result["experiment_url"] = f'{origin}/experiments/{row["experiment_id"]}'
    if row.get("protocol_version") == "1.2":
        result.update(protocol_version="1.2", account_id=str(row["owner_id"]),
                      consent_version=row["consent_version"], blobs=row["blobs"])
    return result


def receipt_card(row, origin):
    return {
        **receipt_document(row, origin), "label": row.get("label"),
        "published_at": wire_time(row["published_at"]) if row["published_at"] else None,
        "attribution": row["attribution"],
        "consent_version": row["consent_version"],
        "custom_suite": row.get("custom_suite"), "package_summary": row.get("package_summary"),
    }


def check_catalog_identity(db, experiment):
    inconsistent = query(db, """
        SELECT EXISTS (
            SELECT 1 FROM experiment_instances x JOIN catalog_instances i ON i.id = x.instance_id
            WHERE x.experiment_id = :experiment
            AND EXISTS (SELECT 1 FROM catalog_entries c WHERE c.instance_id = i.id)
            AND i.uncompressed_bytes <> (x.payload->>'uncompressed_bytes')::bigint
        )
    """, experiment=experiment).scalar_one()
    if inconsistent:
        raise Problem(409, "instance_size", "An instance size differs from its registered content ID.")


def lock(db, scope):
    query(db, "SELECT pg_advisory_xact_lock(hashtextextended(:scope, 0))",
          scope=scope)


def find_receipt(db, owner_id, bundle):
    return one(db, """
        SELECT r.*, e.client_id, b.protocol_version, p.blobs, p.summary AS package_summary
        FROM receipts r JOIN experiments e ON r.experiment_id = e.id
        JOIN bundles b USING (bundle_id) LEFT JOIN mbp12_packages p USING (bundle_id)
        WHERE r.owner_id = :owner AND r.bundle_id = :bundle
    """, owner=owner_id, bundle=bundle)


def store_snapshot(db, owner_id, projection):
    declaration = projection["experiment"]
    client = declaration["experiment_id"]
    lock(db, f"experiment:{owner_id}:{client}")
    core_plan = digest(canonical({
        name: projection["manifest"]["files"][name]["sha256"] for name in PAYLOADS[:4]
    }))
    family = "1.2" if projection["manifest"]["protocol_version"] == "1.2" else "legacy"
    plan = projection["manifest"].get("plan_digest", core_plan)
    row = one(db, """
        SELECT id, plan_digest, protocol_family FROM experiments WHERE owner_id = :owner AND client_id = :client
    """, owner=owner_id, client=client)
    if row is not None and (row["plan_digest"] != plan or row["protocol_family"] != family):
        raise conflict()
    experiment = row["id"] if row else uuid4()
    try:
        if row is None:
            encoded = canonical(declaration)
            query(db, """
                INSERT INTO experiments (id, owner_id, client_id, plan_digest, jcs, payload, protocol_family)
                VALUES (:id, :owner, :client, :digest, :jcs, CAST(:text AS jsonb), :family)
            """, id=experiment, owner=owner_id, client=client, digest=plan, jcs=encoded,
                  text=encoded.decode(), family=family)
            store_plan(db, experiment, projection)
        store_objects(db, ENV, [{"environment_id": item["environment_id"], "jcs": canonical(item).decode()}
                                for item in projection["environments"]], experiment)
        snapshot_runs(db, experiment, projection, core_plan)
    except IntegrityError as error:
        raise conflict() from error
    return experiment


def store_bundle(db, projection):
    query(db, """
        INSERT INTO bundles (bundle_id, protocol_version, manifest)
        VALUES (:bundle, :protocol, CAST(:manifest AS jsonb))
        ON CONFLICT (bundle_id) DO NOTHING
    """, bundle=projection["bundle_id"], protocol=projection["manifest"]["protocol_version"],
          manifest=json_text(projection["manifest"]))


def store_receipt(db, owner, experiment, projection, consent):
    identifier = uuid4()
    row = one(db, """
        INSERT INTO receipts (id, owner_id, experiment_id, bundle_id, consent_version, policy_version,
            attribution, tasks, runs, environments)
        VALUES (:id, :owner, :experiment, :bundle, :consent, :policy, :attribution, :tasks, :runs, :envs)
        RETURNING *, CAST(:client AS uuid) AS client_id
    """, id=identifier, owner=owner["id"], experiment=experiment, bundle=projection["bundle_id"],
          client=projection["experiment"]["experiment_id"],
          consent=consent, policy=POLICY_VERSION, attribution=owner.get("attribution") or "Anonymous",
          tasks=len(projection["tasks"]), runs=len(projection["runs"]),
          envs=len(projection["environments"]))
    query(db, """
        INSERT INTO bundle_runs (receipt_id, experiment_id, run_id)
        SELECT :receipt, :experiment, unnest(CAST(:ids AS uuid[]))
    """, receipt=identifier, experiment=experiment, ids=[item["run_id"] for item in projection["runs"]])
    return row


def accept(db, owner, projection, raw, public_zip, consent, origin):
    bundle = projection["bundle_id"]
    lock(db, f"bundle:{owner['id']}:{bundle}")
    prior = find_receipt(db, owner["id"], bundle)
    if prior is not None:
        if consent not in {prior["consent_version"], POLICY}:
            raise Problem(403, "consent_required", "Confirm the publication policy version.")
        return receipt_document(prior, origin), False
    if consent != POLICY:
        raise Problem(403, "consent_required", "Confirm the current publication policy version.")
    experiment = store_snapshot(db, owner["id"], projection)
    store_bundle(db, projection)
    query(db, """
        INSERT INTO archives (bundle_id, manifest, sha256, public_zip)
        VALUES (:bundle, CAST(:manifest AS jsonb), :hash, :zip)
        ON CONFLICT (bundle_id) DO NOTHING
    """, bundle=bundle, manifest=json_text(projection["manifest"]),
          hash=hashlib.sha256(public_zip).hexdigest(), zip=public_zip)
    row = store_receipt(db, owner, experiment, projection, consent)
    query(db, "INSERT INTO receipt_archives VALUES (:id, :hash, :zip)", id=row["id"],
          hash=hashlib.sha256(raw).hexdigest(), zip=raw)
    return receipt_document(row, origin), True
