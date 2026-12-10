from typing import Literal
from uuid import UUID, uuid4

from fastapi import APIRouter, Request
from pydantic import BaseModel, Field

from miprism_web.assessment import TARGET
from miprism_web.auth import browser
from miprism_web.db import many, one, query
from miprism_web.errors import Problem, missing
from miprism_web.ingest import check_catalog_identity, receipt_card
from miprism_web.settings import ASSESSMENT

router = APIRouter(prefix="/api/v1")
State = Literal["pending_review", "published", "rejected", "withdrawn"]


def visibility_lock(db, *, shared=False):
    function = "pg_advisory_xact_lock_shared" if shared else "pg_advisory_xact_lock"
    query(db, f"SELECT {function}(93462915)")


def activate(db, receipt):
    query(db, """
        UPDATE observations SET first_published_at = transaction_timestamp()
        WHERE first_published_at IS NULL AND id IN (
            SELECT r.observation_id FROM bundle_runs b
            JOIN runs r USING (experiment_id, run_id) WHERE b.receipt_id = :receipt
        )
    """, receipt=receipt)
    query(db, """
        INSERT INTO public_rows (
            experiment_id, run_id, observation_id, task_id, attempt_no, source_count,
            activated_at, published_at, instance_id, instance_name, solver, solver_version, cpu,
            ram_bytes, threads, rows, cols, nnz, wall, peak_bytes, status, seed, config_id,
            time_limit, wall_limit, memory_limit, target_gap, container, target_met, gap_kind, gap_value
        )
        SELECT r.experiment_id, r.run_id, o.id, r.task_id, r.attempt_no, 1,
            transaction_timestamp(), o.first_published_at,
            t.instance_id, i.payload->>'name',
            c.payload#>>'{solver,name}', r.payload#>>'{actual,solver_version}',
            e.payload->>'cpu_model', (e.payload->>'memory_total_bytes')::bigint,
            (c.payload#>>'{request,threads}')::bigint,
            (r.payload#>>'{model_observation,rows}')::bigint,
            (r.payload#>>'{model_observation,columns}')::bigint,
            (r.payload#>>'{model_observation,nonzeros}')::bigint,
            (r.payload#>>'{measurement,wall_time_s}')::double precision,
            (r.payload#>>'{measurement,peak_memory_bytes}')::bigint,
            CASE WHEN r.payload#>>'{execution,outcome}' = 'returned'
                 THEN coalesce(r.payload#>>'{result,status}', 'unknown')
                 ELSE r.payload#>>'{execution,outcome}' END,
            (c.payload#>>'{request,seed}')::bigint, t.config_id,
            (c.payload#>>'{request,solver_time_limit_s}')::double precision,
            (c.payload#>>'{request,wall_limit_s}')::double precision,
            (c.payload#>>'{request,memory_limit_bytes}')::bigint,
            (c.payload#>>'{request,relative_gap}')::double precision,
            (r.payload#>>'{actual,container}')::boolean,
            (a.payload->>'reported_target_met')::boolean,
            a.payload#>>'{gap,kind}', (a.payload#>>'{gap,value}')::double precision
        FROM bundle_runs b JOIN runs r USING (experiment_id, run_id)
        JOIN observations o ON o.id = r.observation_id
        JOIN assessments a ON a.observation_id = o.id AND a.version = :version AND a.target = :target
        JOIN tasks t USING (experiment_id, task_id)
        JOIN experiment_instances i ON i.experiment_id = t.experiment_id AND i.instance_id = t.instance_id
        JOIN configurations c ON c.id = t.config_id
        JOIN environments e ON e.experiment_id = r.experiment_id AND e.environment_id = r.environment_id
        WHERE b.receipt_id = :receipt
        ON CONFLICT (experiment_id, run_id) DO UPDATE SET source_count = public_rows.source_count + 1
    """, receipt=receipt, version=ASSESSMENT, target=TARGET)


def deactivate(db, receipt):
    membership = """
        EXISTS (
            SELECT 1 FROM bundle_runs b WHERE b.receipt_id = :receipt
            AND b.experiment_id = p.experiment_id AND b.run_id = p.run_id
        )
    """
    query(db, f"DELETE FROM public_rows p WHERE source_count = 1 AND {membership}", receipt=receipt)
    query(db, f"UPDATE public_rows p SET source_count = source_count - 1 WHERE {membership}",
          receipt=receipt)
    query(db, """
        UPDATE dataset_releases d SET withdrawn_at = clock_timestamp()
        WHERE withdrawn_at IS NULL AND EXISTS (
            SELECT 1 FROM dataset_sources x WHERE x.version = d.version AND x.receipt_id = :receipt
        )
    """, receipt=receipt)


def refresh_summary(db):
    query(db, """
        UPDATE public_summary SET
            published_runs = totals.runs, experiments = totals.experiments,
            instances = totals.instances, cpus = totals.cpus, visibility_epoch = visibility_epoch + 1
        FROM (
            SELECT count(DISTINCT observation_id) AS runs, count(DISTINCT experiment_id) AS experiments,
                count(DISTINCT instance_id) AS instances, count(DISTINCT cpu) AS cpus
            FROM public_rows
        ) AS totals
    """)


def refresh_profile_rows(db, receipt):
    query(db, """
        DELETE FROM public_profile_rows WHERE profile_id IN (
            SELECT profile_id FROM receipt_profiles WHERE receipt_id = :receipt
        )
    """, receipt=receipt)
    query(db, """
        INSERT INTO public_profile_rows (profile_id,receipt_id,bundle_id,activated_at,feature_id,feature_status)
        SELECT DISTINCT ON (a.profile_id) a.profile_id,a.receipt_id,a.bundle_id,
            min(a.published_at) OVER (PARTITION BY a.profile_id),f.feature_id,f.status
        FROM receipt_profiles changed JOIN approved_profile_receipts a ON a.profile_id = changed.profile_id
        JOIN run_profiles p ON p.id = a.profile_id
        JOIN runs r ON r.experiment_id = p.experiment_id AND r.run_id = p.run_id
        JOIN tasks t ON t.experiment_id = r.experiment_id AND t.task_id = r.task_id
        LEFT JOIN approved_feature_receipts f ON f.receipt_id = a.receipt_id AND f.instance_id = t.instance_id
        WHERE changed.receipt_id = :receipt
        ORDER BY a.profile_id,a.published_at DESC,a.receipt_id
    """, receipt=receipt)


def change_state(db, identifier, account, state, reason, *, owner_only=False):
    visibility_lock(db)
    row = one(db, """
        SELECT r.*, e.client_id, e.payload->>'label' AS label, e.payload->'custom_suite' AS custom_suite,
            b.protocol_version, p.blobs, p.summary AS package_summary
        FROM receipts r JOIN experiments e ON e.id = r.experiment_id
        JOIN bundles b USING (bundle_id) LEFT JOIN mbp12_packages p USING (bundle_id)
        WHERE r.id = :id FOR UPDATE OF r
    """, id=identifier)
    if row is None or (owner_only and row["owner_id"] != account):
        raise missing()
    old = row["state"]
    if old == state:
        return row
    allowed = {
        "pending_review": {"published", "rejected", "withdrawn"},
        "published": {"withdrawn"},
        "withdrawn": {"published"} if not owner_only else set(),
        "rejected": set(),
    }
    if state not in allowed[old]:
        raise Problem(409, "publication_state", "This publication transition is unavailable.")
    # A contributor's withdrawal revokes their consent until they submit fresh authorization.
    if state == "published" and query(db, """
        SELECT EXISTS (
            SELECT 1 FROM moderation_events event JOIN receipts r ON r.id = event.receipt_id
            WHERE event.receipt_id = :id AND event.state = 'withdrawn' AND event.actor_id = r.owner_id
        )
    """, id=identifier).scalar_one():
        raise Problem(409, "withdrawn_by_owner", "The contributor withdrew publication consent.")
    updated = one(db, """
        UPDATE receipts SET state = :state, published_at = CASE
            WHEN :state = 'published' THEN transaction_timestamp() ELSE published_at END
        WHERE id = :id RETURNING *
    """, state=state, id=identifier)
    if state == "published":
        check_catalog_identity(db, row["experiment_id"])
        activate(db, identifier)
        refresh_profile_rows(db, identifier)
        refresh_summary(db)
    elif old == "published":
        deactivate(db, identifier)
        refresh_profile_rows(db, identifier)
        refresh_summary(db)
    query(db, """
        INSERT INTO moderation_events (id, receipt_id, actor_id, state, reason)
        VALUES (:id, :receipt, :actor, :state, :reason)
    """, id=uuid4(), receipt=identifier, actor=account, state=state, reason=reason)
    return {**row, **updated}


class Review(BaseModel):
    state: Literal["published", "rejected", "withdrawn"]
    reason: str | None = Field(default=None, max_length=400)


@router.get("/admin/receipts")
def queue(request: Request, state: State = "pending_review"):
    with request.app.state.engine.connect() as db:
        browser(db, request, admin=True)
        rows = many(db, """
            SELECT r.*, e.client_id, e.payload->>'label' AS label, b.manifest,
                b.protocol_version, p.blobs, p.summary AS package_summary,
                e.payload->'custom_suite' AS custom_suite,
                EXISTS (
                    SELECT 1 FROM experiments other
                    WHERE other.client_id = e.client_id AND other.id <> e.id AND (
                        other.plan_digest <> e.plan_digest OR EXISTS (
                            SELECT 1 FROM bundle_runs b JOIN runs own USING (experiment_id, run_id)
                            JOIN runs theirs ON theirs.experiment_id = other.id
                                AND theirs.task_id = own.task_id AND theirs.attempt_no = own.attempt_no
                            WHERE b.receipt_id = r.id AND own.observation_id <> theirs.observation_id
                        )
                    )
                ) AS cross_account_conflict,
                (SELECT count(*) FROM bundle_runs b JOIN runs own USING (experiment_id, run_id)
                 WHERE b.receipt_id = r.id AND EXISTS (
                    SELECT 1 FROM public_rows p WHERE p.observation_id = own.observation_id
                    AND p.experiment_id <> e.id
                 )) AS duplicates,
                (SELECT count(DISTINCT own.task_id) FROM bundle_runs b
                 JOIN runs own USING (experiment_id, run_id) WHERE b.receipt_id = r.id) AS attempted,
                (SELECT jsonb_agg(jsonb_build_object('state', m.state, 'reason', m.reason,
                        'created_at', m.created_at) ORDER BY m.created_at)
                 FROM moderation_events m WHERE m.receipt_id = r.id) AS history
            FROM receipts r JOIN experiments e ON e.id = r.experiment_id
            JOIN bundles b USING (bundle_id) LEFT JOIN mbp12_packages p USING (bundle_id)
            WHERE r.state = :state ORDER BY r.received_at DESC LIMIT 100
        """, state=state)
    return {"items": [
        {**receipt_card(row, request.app.state.settings.origin), "manifest": row["manifest"],
         "cross_account_conflict": row["cross_account_conflict"], "duplicates": row["duplicates"],
         "attempted": row["attempted"], "history": row["history"] or []}
        for row in rows
    ]}


@router.post("/admin/receipts/{receipt_id}")
def review(request: Request, receipt_id: UUID, decision: Review):
    if decision.state != "published" and not (decision.reason or "").strip():
        raise Problem(422, "review_reason", "Enter a reason for this decision.")
    with request.app.state.engine.begin() as db:
        actor = browser(db, request, change=True, admin=True)
        row = change_state(db, receipt_id, actor["id"], decision.state, decision.reason)
    return receipt_card(row, request.app.state.settings.origin)


@router.post("/account/receipts/{receipt_id}/withdraw")
def withdraw(request: Request, receipt_id: UUID):
    with request.app.state.engine.begin() as db:
        actor = browser(db, request, change=True)
        row = change_state(db, receipt_id, actor["id"], "withdrawn", "Contributor withdrawal",
                           owner_only=True)
    return receipt_card(row, request.app.state.settings.origin)
