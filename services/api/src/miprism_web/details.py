from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Query, Request

from miprism_web.db import many, one, wire_time
from miprism_web.downloads import package_response
from miprism_web.errors import missing
from miprism_web.explorer import attachment

router = APIRouter(prefix="/api/v1")
Page = Annotated[int, Query(ge=1, le=10000)]


PUBLIC_EXPERIMENT = """
SELECT e.id, e.payload AS experiment, p.first_published, p.last_published,
    totals.attempted, totals.attempts, totals.returned, totals.target_met, totals.retries
FROM experiments e
JOIN LATERAL (
    SELECT min(r.published_at) AS first_published, max(r.published_at) AS last_published
    FROM receipts r WHERE r.experiment_id = e.id AND r.state = 'published'
) p ON p.first_published IS NOT NULL
JOIN LATERAL (
    SELECT count(DISTINCT pr.task_id) AS attempted, count(*) AS attempts,
        count(*) FILTER (WHERE r.payload#>>'{execution,outcome}' = 'returned') AS returned,
        count(*) FILTER (WHERE pr.target_met IS TRUE) AS target_met,
        count(*) FILTER (WHERE pr.attempt_no > 1) AS retries
    FROM public_rows pr JOIN runs r ON r.experiment_id = pr.experiment_id AND r.run_id = pr.run_id
    WHERE pr.experiment_id = e.id
) totals ON true
"""


def experiment_item(row):
    planned = row["experiment"]["task_count"]
    return {
        "id": str(row["id"]), "experiment": row["experiment"], "planned": planned,
        "attempted": row["attempted"], "pending": planned - row["attempted"],
        "attempts": row["attempts"], "returned": row["returned"], "target_met": row["target_met"],
        "retries": row["retries"],
        "first_published": wire_time(row["first_published"]),
        "last_published": wire_time(row["last_published"]),
    }


@router.get("/experiments")
def experiments(request: Request, page: Page = 1):
    with request.app.state.engine.connect() as db:
        rows = many(db, PUBLIC_EXPERIMENT + """
            ORDER BY p.last_published DESC, e.id LIMIT 51 OFFSET :skip
        """, skip=(page - 1) * 50)
    return {"items": [experiment_item(row) for row in rows[:50]], "has_more": len(rows) > 50}


@router.get("/experiments/{experiment_id}")
def experiment(request: Request, experiment_id: UUID):
    with request.app.state.engine.connect().execution_options(isolation_level="REPEATABLE READ") as db:
        row = one(db, PUBLIC_EXPERIMENT + " WHERE e.id = :id", id=experiment_id)
        if row is None:
            raise missing()
        snapshots = many(db, """
            SELECT r.bundle_id, r.published_at, r.attribution, r.runs, b.protocol_version,
                COALESCE(a.sha256, m.index_sha256) AS sha256
            FROM receipts r JOIN bundles b USING (bundle_id)
            LEFT JOIN archives a USING (bundle_id) LEFT JOIN mbp12_packages m USING (bundle_id)
            WHERE r.experiment_id = :id AND r.state = 'published' ORDER BY r.published_at DESC
        """, id=experiment_id)
        configs = many(db, """
            SELECT DISTINCT c.payload AS item FROM tasks t JOIN configurations c ON c.id = t.config_id
            WHERE t.experiment_id = :id
        """, id=experiment_id)
        environments = many(db, """
            SELECT DISTINCT e.payload AS item FROM public_rows p
            JOIN runs r ON r.experiment_id = p.experiment_id AND r.run_id = p.run_id
            JOIN environments e ON e.experiment_id = r.experiment_id AND e.environment_id = r.environment_id
            WHERE p.experiment_id = :id
        """, id=experiment_id)
        outcomes = many(db, """
            SELECT r.payload#>>'{execution,outcome}' AS outcome, count(*) AS count
            FROM public_rows p JOIN runs r USING (experiment_id, run_id)
            WHERE p.experiment_id = :id GROUP BY outcome ORDER BY outcome
        """, id=experiment_id)
        feature_coverage = many(db, """
            SELECT status, count(DISTINCT instance_id) AS count
            FROM approved_feature_receipts WHERE experiment_id = :id GROUP BY status
        """, id=experiment_id)
        profile_coverage = many(db, """
            SELECT coalesce(r.coverage,'legacy') AS state,count(*) AS count
            FROM public_rows p LEFT JOIN run_profiles r ON r.experiment_id = p.experiment_id AND r.run_id = p.run_id
            AND EXISTS (SELECT 1 FROM approved_profile_receipts m WHERE m.profile_id = r.id)
            WHERE p.experiment_id = :id GROUP BY state
        """, id=experiment_id)
        instance_count = one(db, """
            SELECT count(*) AS count FROM experiment_instances WHERE experiment_id = :id
        """, id=experiment_id)["count"]
    return {
        **experiment_item(row), "snapshots": [dict(item) for item in snapshots],
        "configurations": [item["item"] for item in configs],
        "environments": [item["item"] for item in environments],
        "outcomes": {item["outcome"]: item["count"] for item in outcomes},
        "feature_coverage": {item["status"]: item["count"] for item in feature_coverage},
        "profile_coverage": {item["state"]: item["count"] for item in profile_coverage},
        "planned_instances": instance_count,
    }


@router.get("/experiments/{experiment_id}/tasks")
def tasks(request: Request, experiment_id: UUID, page: Page = 1):
    with request.app.state.engine.connect().execution_options(isolation_level="REPEATABLE READ") as db:
        if one(db, """
            SELECT id FROM receipts WHERE experiment_id = :id AND state = 'published' LIMIT 1
        """, id=experiment_id) is None:
            raise missing()
        rows = many(db, """
            SELECT t.payload AS task, i.payload->>'name' AS name, c.payload AS configuration,
                (SELECT jsonb_agg(jsonb_build_object('public_id', p.observation_id, 'status', p.status,
                        'attempt_no', p.attempt_no) ORDER BY p.attempt_no)
                 FROM public_rows p WHERE p.experiment_id = t.experiment_id
                 AND p.task_id = t.task_id) AS attempts
            FROM tasks t
            JOIN experiment_instances i ON i.experiment_id = t.experiment_id AND i.instance_id = t.instance_id
            JOIN configurations c ON c.id = t.config_id
            WHERE t.experiment_id = :id ORDER BY t.task_id LIMIT 51 OFFSET :skip
        """, id=experiment_id, skip=(page - 1) * 50)
    return {
        "items": [{**row, "attempts": row["attempts"] or []} for row in rows[:50]],
        "has_more": len(rows) > 50,
    }


@router.get("/instances")
def instances(request: Request, page: Page = 1, q: Annotated[str, Query(max_length=150)] = "",
              feature_status: Annotated[str | None, Query(max_length=32)] = None):
    from miprism_web.explorer import pattern

    with request.app.state.engine.connect() as db:
        rows = many(db, """
            SELECT i.*, (SELECT count(DISTINCT observation_id) FROM public_rows p
                WHERE p.instance_id = i.id) AS runs,
                (SELECT array_agg(DISTINCT e.label ORDER BY e.label) FROM public_catalog_entries e
                 WHERE e.instance_id = i.id) AS suites,
                array(SELECT DISTINCT e.status FROM approved_feature_receipts e
                    WHERE e.instance_id = i.id ORDER BY e.status) AS feature_statuses
            FROM public_instances i
            WHERE EXISTS (SELECT 1 FROM public_catalog_entries e WHERE e.instance_id = i.id)
            AND (lower(i.name) LIKE :search ESCAPE '!' OR i.id LIKE :prefix ESCAPE '!')
            AND (CAST(:status AS text) IS NULL OR EXISTS (
                SELECT 1 FROM approved_feature_receipts a WHERE a.instance_id = i.id AND a.status = :status
            ))
            ORDER BY i.name, i.id LIMIT 51 OFFSET :skip
        """, search="%" + pattern(q) + "%", prefix="sha256:" + pattern(q.removeprefix("sha256:")) + "%",
              status=feature_status, skip=(page - 1) * 50)
    return {"items": [dict(row) for row in rows[:50]], "has_more": len(rows) > 50}


@router.get("/instances/{instance_id}")
def instance(request: Request, instance_id: str):
    with request.app.state.engine.connect().execution_options(isolation_level="REPEATABLE READ") as db:
        registry = many(db, """
            SELECT suite, label, version, manifest_digest, name, min(source) AS source
            FROM public_catalog_entries WHERE instance_id = :id
            GROUP BY suite, label, version, manifest_digest, name ORDER BY label, suite, name
        """, id=instance_id)
        if not registry:
            raise missing()
        item = one(db, "SELECT * FROM public_instances WHERE id = :id", id=instance_id)
        observations = many(db, """
            SELECT p.solver, r.payload->'model_observation' AS observation,
                count(DISTINCT p.observation_id) AS runs
            FROM public_rows p JOIN runs r USING (experiment_id, run_id)
            WHERE p.instance_id = :id AND jsonb_typeof(r.payload->'model_observation') = 'object'
            GROUP BY p.solver, observation ORDER BY runs DESC, p.solver LIMIT 100
        """, id=instance_id)
    return {**item, "catalog": [dict(row) for row in registry],
            "model_observations": [dict(row) for row in observations]}


@router.get("/bundles/{bundle_id}/download")
def bundle_download(request: Request, bundle_id: str):
    with request.app.state.engine.connect() as db:
        package = one(db, """
            SELECT m.*, a.id AS receipt_id FROM mbp12_packages m
            JOIN LATERAL (
                SELECT r.id FROM receipts r WHERE r.bundle_id = m.bundle_id AND r.state = 'published'
                ORDER BY r.id LIMIT 1
            ) a ON true WHERE m.bundle_id = :id
        """, id=bundle_id)
        if package is not None:
            chunks = many(db, """
                SELECT rb.sha256, b.stored_bytes FROM receipt_blobs rb JOIN blobs b USING (sha256)
                WHERE rb.receipt_id = :receipt ORDER BY rb.sha256
            """, receipt=package["receipt_id"])
            return package_response(request.app.state.storage, package, chunks)
        data = one(db, """
            SELECT a.sha256, a.public_zip FROM archives a WHERE a.bundle_id = :id
            AND EXISTS (SELECT 1 FROM receipts r WHERE r.bundle_id = a.bundle_id AND r.state = 'published')
        """, id=bundle_id)
    if data is None:
        raise missing()
    return attachment(data["public_zip"], bundle_id.removeprefix("sha256:") + ".miprism.zip",
                      **{"X-Archive-SHA256": data["sha256"]})
