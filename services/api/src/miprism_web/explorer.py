import base64
import csv
import hashlib
import hmac
import io
import json
import math
from datetime import UTC, datetime
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Query, Request
from fastapi.responses import Response
from pydantic import BaseModel, Field

from miprism_web.assessment import TARGET
from miprism_web.db import json_text, many, one, wire_time
from miprism_web.errors import Problem, missing
from miprism_web.settings import ASSESSMENT, MAX_EXPORT

router = APIRouter(prefix="/api/v1")
Sort = Literal[
    "published_desc", "published_asc", "wall_asc", "wall_desc", "peak_asc", "peak_desc",
    "gap_asc", "gap_desc", "instance_asc", "instance_desc",
]
SORTS = {
    "published": ("p.published_at", "timestamptz"),
    "wall": ("p.wall", "double precision"),
    "peak": ("p.peak_bytes", "bigint"),
    "gap": ("(CASE WHEN p.gap_kind = 'pos_inf' THEN 'Infinity'::float8 ELSE p.gap_value END)", "float8"),
    "instance": ("p.instance_name", "text"),
}


class Filters(BaseModel):
    q: str | None = Field(default=None, max_length=200)
    instance: str | None = Field(default=None, max_length=200)
    suite: str | None = Field(default=None, max_length=100)
    solver: str | None = Field(default=None, max_length=80)
    version: str | None = Field(default=None, max_length=200)
    cpu: str | None = Field(default=None, max_length=200)
    status: str | None = Field(default=None, max_length=80)
    threads: int | None = Field(default=None, ge=1, le=2**53 - 1)
    seed: int | None = Field(default=None, ge=0, le=2**53 - 1)
    config_id: str | None = Field(default=None, pattern=r"^sha256:[a-f0-9]{64}$")
    min_rows: int | None = Field(default=None, ge=0, le=2**53 - 1)
    max_rows: int | None = Field(default=None, ge=0, le=2**53 - 1)
    min_cols: int | None = Field(default=None, ge=0, le=2**53 - 1)
    max_cols: int | None = Field(default=None, ge=0, le=2**53 - 1)
    min_nnz: int | None = Field(default=None, ge=0, le=2**53 - 1)
    max_nnz: int | None = Field(default=None, ge=0, le=2**53 - 1)
    min_ram: float | None = Field(default=None, ge=0, le=2**23)
    max_ram: float | None = Field(default=None, ge=0, le=2**23)
    max_time_limit: float | None = Field(default=None, ge=0, allow_inf_nan=False)
    max_wall_limit: float | None = Field(default=None, ge=0, allow_inf_nan=False)
    max_memory_limit: float | None = Field(default=None, ge=0, le=2**23)
    max_target_gap: float | None = Field(default=None, ge=0, allow_inf_nan=False)
    container: bool | None = None
    target_met: bool | None = None
    include_unknown: bool = False
    view: Literal["primary", "latest", "all"] = "primary"
    sort: Sort = "published_desc"
    limit: int = Field(default=50, ge=1, le=100)
    cursor: str | None = Field(default=None, max_length=850)


FilterQuery = Annotated[Filters, Query()]


def signature(filters: Filters) -> str:
    body = json_text(filters.model_dump(mode="json", exclude={"cursor"})).encode()
    return hashlib.sha256(b"miprism-cursor-v2\x00" + body).hexdigest()


def issue_cursor(key, cutoff, filters, direction, row):
    value = row["sort_value"]
    if isinstance(value, datetime):
        value = value.isoformat()
    elif isinstance(value, float) and math.isinf(value):
        value = "Infinity"
    body = json_text([
        signature(filters), cutoff.isoformat(), direction, value, str(row["observation_id"]),
    ]).encode()
    mac = hmac.digest(key, body, "sha256")
    return base64.urlsafe_b64encode(mac + body).decode().rstrip("=")


def read_cursor(filters, key):
    if not filters.cursor:
        return datetime.now(UTC), None, None, None
    try:
        packet = base64.urlsafe_b64decode(filters.cursor + "=" * (-len(filters.cursor) % 4))
        proof, body = packet[:32], packet[32:]
        if not hmac.compare_digest(proof, hmac.digest(key, body, "sha256")):
            raise ValueError
        digest, cutoff, direction, sort_value, tie = json.loads(body)
        if digest != signature(filters) or direction not in ("next", "previous"):
            raise ValueError
        return datetime.fromisoformat(cutoff), direction, sort_value, UUID(tie)
    except (ValueError, TypeError):
        raise Problem(422, "cursor", "Refresh the results for these filter settings.") from None


def view_clause(view, alias):
    if view == "primary":
        return f"{alias}.attempt_no = 1"
    if view == "latest":
        return f"""NOT EXISTS (
            SELECT 1 FROM public_rows newer
            WHERE newer.experiment_id = {alias}.experiment_id AND newer.task_id = {alias}.task_id
            AND newer.attempt_no > {alias}.attempt_no AND newer.activated_at <= :cutoff
        )"""
    return "true"


def pattern(value):
    return value.lower().replace("!", "!!").replace("%", "!%").replace("_", "!_")


def suite_clause(suite, alias):
    if suite.startswith("community-"):
        return f"""EXISTS (
            SELECT 1 FROM experiments e WHERE e.id = {alias}.experiment_id AND e.custom_suite_id = :suite
        )"""
    return f"""EXISTS (
        SELECT 1 FROM catalog_entries ce JOIN experiments e ON e.id = {alias}.experiment_id
        WHERE ce.instance_id = {alias}.instance_id AND ce.suite = :suite AND e.custom_suite_id IS NULL
    )"""


def where(filters, cutoff, *, deduplicate=True):
    conditions = ["p.activated_at <= :cutoff", view_clause(filters.view, "p")]
    if deduplicate:
        same_suite = suite_clause(filters.suite, "duplicate") if filters.suite else "true"
        conditions.append(f"""NOT EXISTS (
            SELECT 1 FROM public_rows duplicate WHERE duplicate.observation_id = p.observation_id
            AND duplicate.experiment_id < p.experiment_id AND duplicate.activated_at <= :cutoff
            AND {view_clause(filters.view, "duplicate")} AND {same_suite}
        )""")
    values = {"cutoff": cutoff}
    if filters.q:
        values["search"] = "%" + pattern(filters.q.strip()) + "%"
        values["fingerprint"] = pattern(filters.q.strip().lower().removeprefix("sha256:")) + "%"
        conditions.append("""(
            lower(p.instance_name) LIKE :search ESCAPE '!'
            OR p.instance_id LIKE ('sha256:' || :fingerprint) ESCAPE '!'
            OR EXISTS (SELECT 1 FROM catalog_entries ce WHERE ce.instance_id = p.instance_id
                       AND lower(ce.name) LIKE :search ESCAPE '!')
        )""")
    if filters.suite:
        values["suite"] = filters.suite
        conditions.append(suite_clause(filters.suite, "p"))
    if filters.instance:
        values["instance"] = filters.instance
        conditions.append("(p.instance_id = :instance OR lower(p.instance_name) = lower(:instance))")
    for key, column in {
        "solver": "solver", "version": "solver_version", "cpu": "cpu", "status": "status",
        "threads": "threads", "seed": "seed", "config_id": "config_id", "container": "container",
        "target_met": "target_met",
    }.items():
        value = getattr(filters, key)
        if value is not None:
            values[key] = value
            conditions.append(f"p.{column} = :{key}")
    numeric = {
        "rows": ("rows", 1), "cols": ("cols", 1), "nnz": ("nnz", 1),
        "ram": ("ram_bytes", 2**30), "memory_limit": ("memory_limit", 2**30),
        "time_limit": ("time_limit", 1), "wall_limit": ("wall_limit", 1),
        "target_gap": ("target_gap", 1),
    }
    for name, (column, scale) in numeric.items():
        for side, operator in [("min", ">="), ("max", "<=")]:
            key = side + "_" + name
            value = getattr(filters, key, None)
            if value is not None:
                values[key] = value * scale
                comparison = f"p.{column} {operator} :{key}"
                if filters.include_unknown:
                    comparison = f"({comparison} OR p.{column} IS NULL)"
                conditions.append(comparison)
    return conditions, values


def result_rows(db, filters, key, *, export=False):
    cutoff, direction, sort_value, tie = read_cursor(filters, key)
    conditions, values = where(filters, cutoff)
    column, order = filters.sort.rsplit("_", 1)
    expression, sql_type = SORTS[column]
    reverse = direction == "previous"
    ascending = (order == "asc") != reverse
    sort_operator = ">" if ascending else "<"
    tie_operator = sort_operator
    sort_dir = "ASC" if ascending else "DESC"
    null_order = "FIRST" if reverse else "LAST"
    tie_dir = sort_dir
    if direction:
        values["tie"] = tie
        tie_comparison = f"p.observation_id {tie_operator} :tie"
        if sort_value is None:
            clause = f"({expression} IS NULL AND {tie_comparison})"
            if reverse:
                clause = f"({expression} IS NOT NULL OR {clause})"
        else:
            values["sort_value"] = sort_value
            marker = f"CAST(:sort_value AS {sql_type})"
            clause = f"(({expression}, p.observation_id) {sort_operator} ({marker}, :tie))"
            if not reverse and column not in {"published", "instance"}:
                clause = f"({clause} OR {expression} IS NULL)"
        conditions.append(clause)
    limit = MAX_EXPORT if export else filters.limit
    rows = many(db, f"""
        SELECT p.*, {expression} AS sort_value FROM public_rows p
        WHERE {" AND ".join(conditions)}
        ORDER BY {expression} {sort_dir} NULLS {null_order}, p.observation_id {tie_dir}
        LIMIT :fetch
    """, fetch=limit + 1, **values)
    overflow = len(rows) > limit
    rows = rows[:limit]
    if reverse:
        rows.reverse()
    next_cursor = previous_cursor = None
    if rows:
        if (direction == "previous") or overflow:
            if not reverse or direction == "previous":
                next_cursor = issue_cursor(key, cutoff, filters, "next", rows[-1])
        if (reverse and overflow) or direction == "next":
            previous_cursor = issue_cursor(key, cutoff, filters, "previous", rows[0])
    return rows, next_cursor, previous_cursor, overflow


def list_item(row):
    gap = {"kind": row["gap_kind"]}
    if row["gap_kind"] == "finite":
        gap["value"] = row["gap_value"]
    return {
        "public_id": str(row["observation_id"]), "experiment_id": str(row["experiment_id"]),
        "instance": {"id": row["instance_id"], "name": row["instance_name"]},
        "solver": {"name": row["solver"], "version": row["solver_version"]},
        "cpu": row["cpu"], "ram_bytes": row["ram_bytes"], "threads": row["threads"],
        "rows": row["rows"], "cols": row["cols"], "nnz": row["nnz"],
        "wall_time_s": row["wall"], "peak_memory_bytes": row["peak_bytes"],
        "status": row["status"], "published_at": wire_time(row["published_at"]),
        "task_id": row["task_id"], "attempt_no": row["attempt_no"], "gap": gap,
        "reported_target_met": row["target_met"],
    }


@router.get("/runs")
def runs(request: Request, filters: FilterQuery):
    with request.app.state.engine.connect() as db:
        rows, after, before, _ = result_rows(db, filters, request.app.state.settings.secret)
    return {
        "items": [list_item(row) for row in rows], "next_cursor": after, "previous_cursor": before,
        "has_more": after is not None, "view": filters.view, "assessment_version": ASSESSMENT,
    }


@router.get("/summary")
def summary(request: Request):
    with request.app.state.engine.connect() as db:
        row = one(db, "SELECT published_runs, experiments, instances, cpus FROM public_summary")
    return dict(row)


@router.get("/facets")
def facets(request: Request, filters: FilterQuery):
    cutoff = datetime.now(UTC)
    conditions, parameters = where(filters, cutoff)
    predicate = " AND ".join(conditions)
    suite_conditions, _ = where(filters, cutoff, deduplicate=False)
    suite_predicate = " AND ".join(suite_conditions)
    with request.app.state.engine.connect() as db:
        output = {}
        for name, column in {
            "solver": "solver", "version": "solver_version", "cpu": "cpu",
            "threads": "threads", "status": "status",
        }.items():
            values = many(db, f"""
                SELECT p.{column} AS value, count(*) AS count FROM public_rows p
                WHERE p.{column} IS NOT NULL AND {predicate}
                GROUP BY p.{column} ORDER BY count DESC, p.{column} LIMIT 100
            """, **parameters)
            output[name] = [dict(row) for row in values]
        output["suite"] = [dict(row) for row in many(db, f"""
            SELECT ce.suite AS value, ce.suite AS label, count(DISTINCT p.observation_id) AS count
            FROM public_rows p JOIN catalog_entries ce ON ce.instance_id = p.instance_id
            JOIN experiments e ON e.id = p.experiment_id AND e.custom_suite_id IS NULL
            WHERE {suite_predicate} GROUP BY ce.suite
            UNION ALL
            SELECT e.custom_suite_id AS value, e.payload#>>'{{custom_suite,name}}' AS label,
                   count(DISTINCT p.observation_id) AS count
            FROM public_rows p JOIN experiments e ON e.id = p.experiment_id AND e.custom_suite_id IS NOT NULL
            WHERE {suite_predicate} GROUP BY e.custom_suite_id, e.payload#>>'{{custom_suite,name}}'
            ORDER BY label, value
        """, **parameters)]
    return output


def run_details(db, identifier, *, experiment=None):
    row = one(db, """
        SELECT p.*, r.payload AS run, i.payload AS instance_payload, c.payload AS configuration,
            t.payload AS task, e.payload AS environment, a.payload AS assessment
        FROM public_rows p JOIN runs r USING (experiment_id, run_id)
        JOIN tasks t ON t.experiment_id = p.experiment_id AND t.task_id = p.task_id
        JOIN configurations c ON c.id = t.config_id
        JOIN experiment_instances i ON i.experiment_id = p.experiment_id AND i.instance_id = t.instance_id
        JOIN environments e ON e.experiment_id = p.experiment_id AND e.environment_id = r.environment_id
        JOIN assessments a ON a.observation_id = p.observation_id AND a.version = :version AND a.target = :target
        WHERE p.observation_id = :id AND (CAST(:experiment AS uuid) IS NULL OR p.experiment_id = :experiment)
        ORDER BY p.experiment_id LIMIT 1
    """, id=identifier, experiment=experiment, version=ASSESSMENT, target=TARGET)
    if row is None:
        raise missing()
    history = many(db, """
        SELECT p.* FROM public_rows p WHERE p.experiment_id = :experiment AND p.task_id = :task
        ORDER BY p.attempt_no
    """, experiment=row["experiment_id"], task=row["task_id"])
    return {
        **list_item(row), **{name: row[name] for name in
                             ("run", "instance_payload", "configuration", "task", "environment", "assessment")},
        "history": [list_item(item) for item in history],
    }


@router.get("/runs/{public_id}")
def run(request: Request, public_id: UUID):
    with request.app.state.engine.connect().execution_options(isolation_level="REPEATABLE READ") as db:
        return run_details(db, public_id)


def attachment(data, name, media="application/zip", **headers):
    return Response(data, media_type=media, headers={
        "Content-Disposition": f'attachment; filename="{name}"',
        "Cache-Control": "no-store", **headers,
    })


@router.get("/runs/{public_id}/download")
def run_download(request: Request, public_id: UUID):
    with request.app.state.engine.connect().execution_options(isolation_level="REPEATABLE READ") as db:
        data = run_details(db, public_id)
    return attachment(json_text(data) + "\n", f"run-{public_id}.json", "application/json")


@router.get("/exports/{format}")
def export(request: Request, format: Literal["csv", "jsonl"], filters: FilterQuery):
    filters = filters.model_copy(update={"cursor": None})
    with request.app.state.engine.connect() as db:
        rows, _, _, overflow = result_rows(db, filters, request.app.state.settings.secret, export=True)
    if overflow:
        raise Problem(422, "export_limit", "Refine the filters or use a versioned dataset.")
    metadata = {
        "kind": "metadata", "generated_at": wire_time(datetime.now(UTC)),
        "selection": filters.model_dump(exclude_none=True, exclude={"limit", "cursor"}),
        "assessment_version": ASSESSMENT,
    }
    data = [list_item(row) for row in rows]
    if format == "jsonl":
        output = "\n".join(json_text(item) for item in [metadata, *data]) + "\n"
        return attachment(output, "miprism-runs.jsonl", "application/x-ndjson")
    output = io.StringIO(newline="")
    writer = csv.writer(output)
    columns = (
        "public_id", "experiment_id", "instance", "instance_id", "solver", "version", "cpu",
        "threads", "ram_bytes", "rows", "cols", "nnz", "wall_time_s", "peak_memory_bytes", "status",
        "gap_kind", "gap_relative", "reported_target_met", "attempt_no", "published_at",
    )
    writer.writerow([*columns, "generated_at", "view", "assessment_version", "filters"])
    for row in data:
        row = {**row, "instance_id": row["instance"]["id"], "instance": row["instance"]["name"],
               "version": row["solver"]["version"], "solver": row["solver"]["name"],
               "gap_kind": row["gap"]["kind"], "gap_relative": row["gap"].get("value")}
        writer.writerow([
            *(spreadsheet_value(row.get(column)) for column in columns),
            metadata["generated_at"], filters.view, ASSESSMENT, json_text(metadata["selection"]),
        ])
    return attachment(output.getvalue(), "miprism-runs.csv", "text/csv")


def spreadsheet_value(value):
    if isinstance(value, str) and value.lstrip().startswith(("=", "+", "-", "@")):
        return "'" + value
    return value
