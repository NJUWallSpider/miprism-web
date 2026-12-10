"""Merge validated 1.2 objects and their exact receipt membership."""

from uuid import uuid4

from miprism.protocol.canonical import canonical, digest

from miprism_web.db import json_text, many, query
from miprism_web.ingest import (
    conflict,
    find_receipt,
    receipt_document,
    store_bundle,
    store_objects,
    store_receipt,
    store_snapshot,
)

ARTIFACT = ("feature_artifacts", "id text, instance_id text, registry text, status text", ("id",))
BINDING = ("experiment_features", "instance_id text, feature_id text, status text", ("instance_id",))
PROFILE = (
    "run_profiles",
    "id uuid, run_id uuid, public_id uuid, digest text, registry text, coverage text",
    ("run_id",),
)
QUALITY = "quality-v2"


def store_plan(db, experiment, content):
    observation_plan = canonical(content["observation_plan"])
    disclosure = json_text(content["manifest"]["disclosure"])
    query(db, """
        INSERT INTO observation_plans (experiment_id,jcs,payload,disclosure)
        VALUES (:id,:jcs,CAST(:payload AS jsonb),CAST(:disclosure AS jsonb))
        ON CONFLICT DO NOTHING
    """, id=experiment, jcs=observation_plan, payload=observation_plan.decode(), disclosure=disclosure)
    matches = query(db, """
        SELECT jcs = :jcs AND disclosure = CAST(:disclosure AS jsonb)
        FROM observation_plans WHERE experiment_id = :id
    """, id=experiment, jcs=observation_plan, disclosure=disclosure).scalar_one()
    if not matches:
        raise conflict()


def store_features(db, experiment, items):
    artifacts, bindings = [], []
    for item in items:
        identity = item.get("feature_id")
        key = item["instance_id"]
        data = canonical(item).decode()
        if identity:
            artifacts.append({"id": identity, "instance_id": key, "registry": item["registry_digest"],
                              "status": item["status"], "jcs": data})
        bindings.append({"instance_id": key, "feature_id": identity, "status": item["status"], "jcs": data})
    store_objects(db, ARTIFACT, artifacts)
    store_objects(db, BINDING, bindings, experiment)


def save_chunks(db, profile, observation):
    chunks = [
        {"stream": stream["kind"], "first_seq": ref["first_seq"], "last_seq": ref["last_seq"],
         "first_ns": ref["first_elapsed_ns"], "last_ns": ref["last_elapsed_ns"],
         "sha256": ref["sha256"], "reference": ref}
        for stream in observation["streams"] for ref in stream["chunks"]
    ]
    query(db, """
        INSERT INTO observation_chunks (profile_id,stream,first_seq,last_seq,first_ns,last_ns,sha256,reference)
        SELECT :id, x.* FROM jsonb_to_recordset(CAST(:chunks AS jsonb))
        AS x(stream text, first_seq bigint, last_seq bigint, first_ns bigint, last_ns bigint, sha256 text, reference jsonb)
        ON CONFLICT DO NOTHING
    """, id=profile, chunks=json_text(chunks))


def store_quality(db, profile, projection):
    summaries = projection.get("summary_v2", {})
    query(db, """
        INSERT INTO run_summary_v2 (
            profile_id, version, first_incumbent_ns, first_target_ns, search_nodes, lp_iterations, presolve_ns, root_ns, payload
        ) VALUES (
            :id, :version, :incumbent, :target, :nodes, :iterations, :presolve, :root, CAST(:data AS jsonb)
        ) ON CONFLICT DO NOTHING
    """, id=profile, version=QUALITY, incumbent=summaries.get("first_incumbent_ns"),
          target=summaries.get("first_target_ns"), nodes=summaries.get("search_nodes"),
          iterations=summaries.get("lp_iterations"), presolve=summaries.get("presolve_ns"),
          root=summaries.get("root_ns"), data=json_text(summaries))


def store_profiles(db, experiment, content):
    observations = content["observations"]
    run_ids = [row["run_id"] for row in observations]
    originals = {str(row["run_id"]): str(row["observation_id"]) for row in many(db, """
        SELECT run_id, observation_id FROM runs WHERE experiment_id = :id AND run_id = ANY(CAST(:runs AS uuid[]))
    """, id=experiment, runs=run_ids)}
    proposed = []
    for row in observations:
        data = canonical(row)
        proposed.append({
            "id": str(uuid4()), "run_id": row["run_id"], "public_id": originals[row["run_id"]],
            "registry": row["registry_digest"], "coverage": row["coverage"], "jcs": data.decode(),
            "digest": digest(data),
        })
    store_objects(db, PROFILE, proposed, experiment)
    actual = {str(row["run_id"]): row["id"] for row in many(db, """
        SELECT id, run_id FROM run_profiles WHERE experiment_id = :id AND run_id = ANY(CAST(:runs AS uuid[]))
    """, id=experiment, runs=run_ids)}
    for row in observations:
        profile = actual[row["run_id"]]
        save_chunks(db, profile, row)
        store_quality(db, profile, {"summary_v2": content.get("quality", {}).get(row["run_id"], {})})
    return list(actual.values())


def accept_package(db, owner, content, consent, origin):
    """Called with the account/Bundle lock, after all referenced files are durable."""
    prior = find_receipt(db, owner["id"], content["bundle_id"])
    if prior:
        return receipt_document(prior, origin), False
    experiment = store_snapshot(db, owner["id"], content)
    store_plan(db, experiment, content)
    store_features(db, experiment, content["features"])
    profiles = store_profiles(db, experiment, content)
    store_bundle(db, content)
    summary = content["summary"]
    query(db, """
        INSERT INTO mbp12_packages (bundle_id, manifest_jcs, index_sha256, index_bytes,
            blob_bytes, expanded_bytes, blobs, summary)
        VALUES (:bundle, :jcs, :hash, :index, :compressed, :expanded, :blobs, CAST(:summary AS jsonb))
        ON CONFLICT DO NOTHING
    """, bundle=content["bundle_id"], jcs=canonical(content["manifest"]), hash=content["index_sha256"],
          index=summary["index_bytes"], compressed=summary["blob_bytes"], expanded=summary["expanded_bytes"],
          blobs=summary["blobs"], summary=json_text(summary))
    row = store_receipt(db, owner, experiment, content, consent)
    query(db, """
        INSERT INTO receipt_profiles (receipt_id,profile_id) SELECT :receipt, unnest(CAST(:ids AS uuid[]))
    """, receipt=row["id"], ids=[str(item) for item in profiles])
    query(db, """
        INSERT INTO receipt_features (receipt_id,experiment_id,instance_id)
        SELECT :receipt, :experiment, unnest(CAST(:ids AS text[]))
    """, receipt=row["id"], experiment=experiment, ids=[item["instance_id"] for item in content["features"]])
    return receipt_document({**row, "protocol_version": "1.2", "blobs": summary["blobs"]}, origin), True
