"""Public model and run profiles, authorized by exact approved receipts."""

from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Query, Request, Response

from miprism_web.db import many, one, wire_time
from miprism_web.errors import missing
from miprism_web.explorer import attachment, run_details
from miprism_web.package_ingest import QUALITY

router = APIRouter(prefix="/api/v1")
RANK = """CASE p.coverage WHEN 'complete' THEN 5 WHEN 'partial' THEN 4
          WHEN 'unavailable' THEN 3 WHEN 'not_collected' THEN 2 WHEN 'withheld' THEN 1 ELSE 0 END"""


def provenance(row):
    return {
        "experiment_id": str(row["experiment_id"]), "receipt_id": str(row["receipt_id"]),
        "bundle_id": row["bundle_id"], "attribution": row["attribution"],
        "published_at": wire_time(row["published_at"]),
    }


def feature_item(row):
    value = row["payload"]
    return {
        "feature_id": row["id"], "instance_id": row["instance_id"], "status": row["status"],
        "spec": value.get("spec"), "registry_digest": row["registry"],
        "reader": value.get("reader"), "config_id": value.get("config_id"),
        "extracted_at": value.get("extracted_at"), "provenance": provenance(row),
    }


@router.get("/registries/{kind}/{digest}")
def registry(request: Request, kind: Literal["feature", "metric"], digest: str, download: bool = False):
    with request.app.state.engine.connect() as db:
        row = one(db, "SELECT payload,jcs FROM registry_catalog WHERE kind = :kind AND digest = :digest",
                  kind=kind, digest=digest)
    if row is None:
        raise missing()
    if download:
        return attachment(row["jcs"], f"{kind}-registry.json", "application/json")
    return row["payload"]


@router.get("/instances/{instance_id}/features")
def features(request: Request, instance_id: str, page: Annotated[int, Query(ge=1, le=10000)] = 1):
    with request.app.state.engine.connect() as db:
        if one(db, "SELECT id FROM public_instances WHERE id = :id", id=instance_id) is None:
            raise missing()
        entries = many(db, """
            SELECT candidate.* FROM (
                SELECT DISTINCT ON (f.id) a.*, f.id, f.registry, f.payload
                FROM approved_feature_receipts a JOIN feature_artifacts f ON f.id = a.feature_id
                WHERE a.instance_id = :id ORDER BY f.id, a.published_at DESC, a.receipt_id
            ) candidate ORDER BY (status = 'complete') DESC, payload->>'extracted_at' DESC, id
            LIMIT 51 OFFSET :skip
        """, id=instance_id, skip=(page - 1) * 50)
        statuses = many(db, """
            SELECT DISTINCT a.status FROM approved_feature_receipts a WHERE a.instance_id = :id
            UNION SELECT 'off' FROM observation_plans o JOIN experiment_instances i USING (experiment_id)
            WHERE i.instance_id = :id AND o.payload->>'feature_policy' = 'off'
            AND EXISTS (SELECT 1 FROM receipts r WHERE r.experiment_id = i.experiment_id AND r.state = 'published')
            UNION SELECT 'legacy' FROM experiment_instances i JOIN experiments e ON e.id = i.experiment_id
            WHERE i.instance_id = :id AND e.protocol_family = 'legacy'
            AND EXISTS (SELECT 1 FROM receipts r WHERE r.experiment_id = i.experiment_id AND r.state = 'published')
        """, id=instance_id)
    return {"items": [feature_item(row) for row in entries[:50]], "has_more": len(entries) > 50,
            "statuses": sorted(row["status"] for row in statuses)}


@router.get("/instances/{instance_id}/features/{feature_id}")
def feature(request: Request, instance_id: str, feature_id: str, download: bool = False):
    with request.app.state.engine.connect() as db:
        rows = many(db, """
            SELECT a.*, f.id, f.registry, f.payload, f.jcs
            FROM approved_feature_receipts a JOIN feature_artifacts f ON f.id = a.feature_id
            WHERE a.instance_id = :id AND f.id = :feature
            ORDER BY a.published_at DESC,a.receipt_id LIMIT 100
        """, id=instance_id, feature=feature_id)
    if not rows:
        raise missing()
    if download:
        return attachment(rows[0]["jcs"], f"feature-{feature_id[7:]}.json", "application/json")
    return {**feature_item(rows[0]), "artifact": rows[0]["payload"], "sources": [provenance(row) for row in rows]}


PROFILE_SELECT = """
    SELECT p.*, q.payload AS quality, o.payload AS observation_plan,
        permitted.receipt_id, permitted.bundle_id, permitted.published_at, permitted.attribution, permitted.source_count,
        permitted.feature_id, coalesce(permitted.feature_status,
            CASE WHEN o.payload->>'feature_policy' = 'off' THEN 'off' ELSE 'unavailable' END
        ) AS feature_status, task.instance_id, cfg.payload AS configuration
    FROM run_profiles p
    JOIN observation_plans o ON o.experiment_id = p.experiment_id
    JOIN runs run ON run.experiment_id = p.experiment_id AND run.run_id = p.run_id
    JOIN tasks task ON task.experiment_id = run.experiment_id AND task.task_id = run.task_id
    JOIN configurations cfg ON cfg.id = task.config_id
    JOIN LATERAL (
        SELECT a.*, f.feature_id, f.status AS feature_status, count(*) OVER () AS source_count
        FROM approved_profile_receipts a
        LEFT JOIN approved_feature_receipts f ON f.receipt_id = a.receipt_id AND f.instance_id = task.instance_id
        WHERE a.profile_id = p.id
        ORDER BY (f.feature_id IS NOT NULL) DESC, a.published_at DESC, a.receipt_id LIMIT 1
    ) permitted ON true
    LEFT JOIN run_summary_v2 q ON q.profile_id = p.id AND q.version = :quality
"""


def get_profile(db, public_id, profile_id):
    row = one(db, PROFILE_SELECT + " WHERE p.public_id = :run AND p.id = :profile",
              run=public_id, profile=profile_id, quality=QUALITY)
    if row is None:
        raise missing()
    return row


def profile_item(row):
    plan = row["observation_plan"]
    observation = row["payload"]
    solver = row["configuration"]["solver"]
    threads = row["configuration"]["request"]["threads"]
    capability = next((item for item in plan["capabilities"]
                       if item["solver"] == solver["name"] and item["threads"] == threads), None)
    return {
        "profile_id": str(row["id"]), "public_id": str(row["public_id"]), "run_id": str(row["run_id"]),
        "instance_id": row["instance_id"], "feature_id": row["feature_id"],
        "feature_status": row["feature_status"], "coverage": row["coverage"],
        "coverage_reason": observation["coverage_reason"], "profile": observation["profile"],
        "registry_digest": row["registry"], "capability": capability, "quality": row["quality"],
        "provenance": provenance(row), "source_count": row["source_count"],
    }


@router.get("/runs/{public_id}/profiles")
def profiles(request: Request, public_id: UUID, page: Annotated[int, Query(ge=1, le=10000)] = 1):
    with request.app.state.engine.connect() as db:
        if one(db, "SELECT observation_id FROM public_rows WHERE observation_id = :id LIMIT 1", id=public_id) is None:
            raise missing()
        rows = many(db, PROFILE_SELECT + f"""
            WHERE p.public_id = :run
            ORDER BY {RANK} DESC, permitted.published_at DESC, p.id LIMIT 51 OFFSET :skip
        """, run=public_id, quality=QUALITY, skip=(page - 1) * 50)
    return {"items": [profile_item(row) for row in rows[:50]], "has_more": len(rows) > 50}


@router.get("/runs/{public_id}/profiles/{profile_id}")
def profile(request: Request, public_id: UUID, profile_id: UUID, download: bool = False):
    with request.app.state.public_engine.connect().execution_options(isolation_level="REPEATABLE READ") as db:
        epoch = one(db, "SELECT visibility_epoch FROM public_summary")["visibility_epoch"]

        def describe():
            row = get_profile(db, public_id, profile_id)
            run = run_details(db, public_id, experiment=row["experiment_id"])
            return {**profile_item(row), "observation": row["payload"], "observation_plan": row["observation_plan"],
                    "run": run}

        result = request.app.state.profile_cache.get((epoch, public_id, profile_id), describe)
    if download:
        return attachment(result + b"\n", f"profile-{profile_id}.json", "application/json")
    return Response(result, media_type="application/json")
