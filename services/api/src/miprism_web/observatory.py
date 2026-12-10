"""Explorer queries use the same granted candidates for rows, facets and exports."""

import base64
import csv
import hmac
import io
import json
import math
from collections import OrderedDict
from concurrent.futures import Future
from datetime import UTC, datetime
from threading import Lock
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Query, Request, Response
from pydantic import Field

from miprism_web.db import json_text, many, one, wire_time
from miprism_web.errors import Problem
from miprism_web.explorer import (
    SORTS,
    Filters,
    attachment,
    list_item,
    signature,
    spreadsheet_value,
    where,
)
from miprism_web.package_ingest import QUALITY
from miprism_web.settings import ASSESSMENT, MAX_EXPORT

router = APIRouter(prefix="/api/v1/observability")
L1_METRICS = {
    "size.density", "vars.binary.fraction", "degree.row_nnz.p50", "degree.col_nnz.p99",
    "graph.components", "scale.log10_abs_coef.range", "matrix.abs_nonzero_coef.max",
}
L2_METRICS = {
    "search_nodes", "lp_iterations", "presolve_ns", "root_ns", "first_incumbent_ns", "first_target_ns",
}


class ReadCache:
    def __init__(self):
        self.entries = OrderedDict()
        self.lock = Lock()

    def get(self, key, load):
        with self.lock:
            pending = self.entries.get(key)
            if pending is not None:
                self.entries.move_to_end(key)
            else:
                entry = self.entries[key] = Future()
                while len(self.entries) > 24:
                    self.entries.popitem(last=False)
        if pending is not None:
            return pending.result()
        try:
            result = json_text(load()).encode()
        except BaseException as error:
            entry.set_exception(error)
            with self.lock:
                if self.entries.get(key) is entry:
                    del self.entries[key]
            raise
        entry.set_result(result)
        return result


class ProfileFilters(Filters):
    profile_mode: Literal["representative", "all"] = "representative"
    profile_id: UUID | None = None
    coverage: str | None = Field(default=None, max_length=32)
    feature_status: str | None = Field(default=None, max_length=32)
    feature_registry: str | None = Field(default=None, max_length=72)
    reader_build: str | None = Field(default=None, max_length=128)
    obs_profile: str | None = Field(default=None, max_length=32)
    metric_registry: str | None = Field(default=None, max_length=72)
    source: str | None = Field(default=None, max_length=64)
    scope: str | None = Field(default=None, max_length=64)
    mode: str | None = Field(default=None, max_length=32)
    evidence: str | None = Field(default=None, max_length=32)
    has_presolve: bool | None = None
    has_root: bool | None = None
    has_bounds: bool | None = None
    has_resources: bool | None = None
    l1_metric: str | None = Field(default=None, max_length=96)
    l1_min: float | None = Field(default=None, allow_inf_nan=False)
    l1_max: float | None = Field(default=None, allow_inf_nan=False)
    l2_metric: str | None = Field(default=None, max_length=96)
    l2_min: float | None = Field(default=None, allow_inf_nan=False)
    l2_max: float | None = Field(default=None, allow_inf_nan=False)


ProfileQuery = Annotated[ProfileFilters, Query()]
STATUS = "coalesce(rp.coverage, CASE WHEN e.protocol_family = 'legacy' THEN 'legacy' ELSE 'unavailable' END)"
FEATURE_STATUS = """coalesce(granted.feature_status,
    CASE WHEN e.protocol_family = 'legacy' THEN 'legacy'
         WHEN plan.payload->>'feature_policy' = 'off' THEN 'off' ELSE 'unavailable' END)"""
COLUMNS = {
    "coverage": STATUS, "feature_status": FEATURE_STATUS, "feature_registry": "f.registry",
    "reader_build": "f.payload#>>'{reader,build_id}'", "obs_profile": "rp.payload->>'profile'",
    "metric_registry": "rp.registry", "mode": "v.payload->>'mode'", "evidence": "v.payload->>'evidence'",
    "has_presolve": "(v.payload->>'has_presolve')::boolean", "has_root": "(v.payload->>'has_root')::boolean",
    "has_bounds": "(v.payload->>'has_bounds')::boolean", "has_resources": "(v.payload->>'has_resources')::boolean",
}
FACET_KEYS = ("solver", "solver_version", "cpu", "threads", "status", "coverage", "feature_status",
              "feature_registry", "reader_build", "metric_registry", "obs_profile", "mode", "evidence")


def candidates(filters, cutoff, *, leading=None, facets=False):
    conditions, params = where(filters, cutoff, deduplicate=False)
    params["quality"] = QUALITY
    if filters.profile_id is not None:
        conditions.append("granted.profile_id = :profile_id")
        params["profile_id"] = filters.profile_id
    for name, expression in COLUMNS.items():
        value = getattr(filters, name)
        if value is not None:
            conditions.append(f"{expression} = :{name}")
            params[name] = value
    for group in ("source", "scope"):
        if value := getattr(filters, group):
            conditions.append(f"jsonb_exists(v.payload->'{group}s', :{group})")
            params[group] = value
    for level, keys in (("l1", L1_METRICS), ("l2", L2_METRICS)):
        metric = getattr(filters, level + "_metric")
        if metric and metric not in keys:
            raise Problem(422, "metric", "Select a registered numeric filter.")
        for side, operator in (("min", ">="), ("max", "<=")):
            key = level + "_" + side
            value = getattr(filters, key)
            if value is not None:
                if metric is None:
                    raise Problem(422, "metric", "Choose the metric for this range.")
                if level == "l1":
                    expression = "(f.payload->'features'->>CAST(:l1_key AS text))::double precision"
                    params[level + "_key"] = metric
                else:
                    expression = "v." + metric
                predicate = f"{expression} {operator} :{key}"
                conditions.append(f"({predicate} OR {expression} IS NULL)" if filters.include_unknown else predicate)
                params[key] = value

    rank = """
        CASE coverage WHEN 'complete' THEN 5 WHEN 'partial' THEN 4 WHEN 'unavailable' THEN 3
             WHEN 'not_collected' THEN 2 WHEN 'withheld' THEN 1 ELSE 0 END DESC,
        profile_activated_at DESC, profile_key
    """
    select = "SELECT * FROM filtered"
    if filters.profile_mode == "representative":
        select = "SELECT DISTINCT ON (observation_id) * FROM filtered ORDER BY observation_id, " + rank
    l0 = "p.observation_id,p.experiment_id,p.instance_id,p.solver,p.solver_version,p.cpu,p.threads,p.status" if facets else "p.*"
    details = "" if facets else """
        ,granted.profile_id,f.id AS feature_id,granted.receipt_id,granted.bundle_id,
        jsonb_build_object('density',f.payload->'features'->'size.density',
                           'binary_fraction',f.payload->'features'->'vars.binary.fraction',
                           'components',f.payload->'features'->'graph.components') AS feature_summary
    """
    return f"""
    WITH {leading + "," if leading else ""} filtered AS (
        SELECT {l0}, coalesce(granted.profile_id,p.experiment_id) AS profile_key,
            coalesce(granted.activated_at,p.activated_at) AS profile_activated_at,
            {STATUS} AS coverage, {FEATURE_STATUS} AS feature_status,
            f.registry AS feature_registry, f.payload#>>'{{reader,build_id}}' AS reader_build,
            rp.registry AS metric_registry, rp.payload->>'profile' AS obs_profile,
            v.payload AS quality, v.payload->>'mode' AS mode, v.payload->>'evidence' AS evidence
            {details}
        FROM public_rows p JOIN experiments e ON e.id = p.experiment_id
        {"JOIN l0_candidates l ON l.observation_id = p.observation_id" if leading else ""}
        LEFT JOIN observation_plans plan ON plan.experiment_id = e.id
        LEFT JOIN run_profiles rp ON rp.experiment_id = p.experiment_id AND rp.run_id = p.run_id
        LEFT JOIN public_profile_rows granted ON granted.profile_id = rp.id AND granted.activated_at <= :cutoff
        LEFT JOIN feature_artifacts f ON f.id = granted.feature_id
        LEFT JOIN run_summary_v2 v ON v.profile_id = granted.profile_id AND v.version = :quality
        WHERE (rp.id IS NULL OR granted.profile_id IS NOT NULL) AND {" AND ".join(conditions)}
    ), chosen AS ({select})
    """, params


def encode_cursor(secret, filters, cutoff, direction, row):
    value = row["sort_value"]
    if isinstance(value, datetime):
        value = value.isoformat()
    elif isinstance(value, float) and math.isinf(value):
        value = "Infinity"
    data = json_text([signature(filters), cutoff.isoformat(), direction, value,
                      str(row["observation_id"]), str(row["profile_key"])]).encode()
    return base64.urlsafe_b64encode(hmac.digest(secret, b"observability-v1" + data, "sha256") + data).decode().rstrip("=")


def decode_cursor(secret, filters):
    if not filters.cursor:
        return datetime.now(UTC), None, None, None, None
    try:
        packet = base64.urlsafe_b64decode(filters.cursor + "=" * (-len(filters.cursor) % 4))
        proof, data = packet[:32], packet[32:]
        if not hmac.compare_digest(proof, hmac.digest(secret, b"observability-v1" + data, "sha256")):
            raise ValueError
        proof, cutoff, direction, value, public_id, profile_id = json.loads(data)
        if proof != signature(filters) or direction not in ("next", "previous"):
            raise ValueError
        return datetime.fromisoformat(cutoff), direction, value, UUID(public_id), UUID(profile_id)
    except (ValueError, TypeError):
        raise Problem(422, "cursor", "Refresh the results for these filter settings.") from None


def results(db, filters, secret, *, export=False):
    cutoff, direction, sort_value, public_id, profile_id = decode_cursor(secret, filters)
    quality_fields = ProfileFilters.model_fields.keys() - Filters.model_fields.keys() - {"profile_mode"}
    fast = filters.profile_mode == "representative" and all(getattr(filters, key) is None for key in quality_fields)
    column, order = filters.sort.rsplit("_", 1)
    expression, sql_type = SORTS[column]
    reverse = direction == "previous"
    ascending = (order == "asc") != reverse
    operator, sort = (">", "ASC") if ascending else ("<", "DESC")
    nulls = "FIRST" if reverse else "LAST"
    boundary, marker_values = "true", {}
    key_order = "p.observation_id" if fast else "p.observation_id,p.profile_key"
    key_values = ":public" if fast else ":public,:profile"
    if direction:
        marker_values.update(public=public_id, profile=profile_id)
        if sort_value is None:
            comparison = f"p.observation_id {operator} :public" if fast else f"({key_order}) {operator} ({key_values})"
            boundary = f"({expression} IS NULL AND {comparison})"
            if reverse:
                boundary = f"({expression} IS NOT NULL OR {boundary})"
        else:
            marker_values["marker"] = sort_value
            boundary = f"({expression},{key_order}) {operator} (CAST(:marker AS {sql_type}),{key_values})"
            if not reverse and column not in ("published", "instance"):
                boundary = f"({boundary} OR {expression} IS NULL)"
    limit = MAX_EXPORT if export else filters.limit
    leading = None
    if fast:
        predicates, _ = where(filters, cutoff)
        leading = f"""l0_candidates AS MATERIALIZED (
            SELECT p.observation_id FROM public_rows p
            WHERE {" AND ".join(predicates)} AND {boundary}
            ORDER BY {expression} {sort} NULLS {nulls},p.observation_id {sort} LIMIT :limit
        )"""
        boundary = "true"
    candidate_sql, values = candidates(filters, cutoff, leading=leading)
    rows = many(db, candidate_sql + f"""
        SELECT p.*, {expression} AS sort_value FROM chosen p WHERE {boundary}
        ORDER BY {expression} {sort} NULLS {nulls}, p.observation_id {sort},p.profile_key {sort}
        LIMIT :limit
    """, limit=limit + 1, **values, **marker_values)
    more = len(rows) > limit
    rows = rows[:limit]
    if reverse:
        rows.reverse()
    before = after = None
    if rows and ((reverse and more) or direction == "next"):
        before = encode_cursor(secret, filters, cutoff, "previous", rows[0])
    if rows and ((not reverse and more) or reverse):
        after = encode_cursor(secret, filters, cutoff, "next", rows[-1])
    return rows, before, after, more


def item(row):
    return {**list_item(row), **{key: row[key] for key in (
        "coverage", "feature_status", "feature_id", "feature_registry", "reader_build", "metric_registry",
        "obs_profile", "mode", "evidence", "quality", "feature_summary", "bundle_id",
    )}, "profile_id": str(row["profile_id"]) if row["profile_id"] else None,
        "receipt_id": str(row["receipt_id"]) if row["receipt_id"] else None}


@router.get("/runs")
def runs(request: Request, filters: ProfileQuery):
    with request.app.state.public_engine.connect().execution_options(isolation_level="REPEATABLE READ") as db:
        def read_page():
            rows, before, after, _ = results(db, filters, request.app.state.settings.secret)
            return {"items": [item(row) for row in rows], "previous_cursor": before, "next_cursor": after,
                    "has_more": after is not None, "view": filters.view, "profile_mode": filters.profile_mode,
                    "assessment_version": ASSESSMENT}

        if filters.cursor:
            content = json_text(read_page())
        else:
            epoch = one(db, "SELECT visibility_epoch FROM public_summary")["visibility_epoch"]
            content = request.app.state.run_cache.get((epoch, signature(filters)), read_page)
    return Response(content, media_type="application/json")


@router.get("/summary")
def summary(request: Request):
    with request.app.state.public_engine.connect() as db:
        row = one(db, """
            SELECT s.*,
                (SELECT coalesce(sum((e.payload->>'task_count')::bigint),0) FROM experiments e
                 WHERE EXISTS (SELECT 1 FROM receipts r WHERE r.experiment_id = e.id AND r.state = 'published')) AS planned_tasks,
                (SELECT count(*) FROM public_rows) AS attempts,
                (SELECT count(DISTINCT instance_id) FROM approved_feature_receipts WHERE feature_id IS NOT NULL) AS feature_instances,
                (SELECT count(DISTINCT p.public_id) FROM run_profiles p
                 WHERE p.coverage IN ('complete','partial') AND EXISTS (
                    SELECT 1 FROM approved_profile_receipts m WHERE m.profile_id = p.id
                 )) AS profiled_runs
            FROM public_summary s
        """)
    return dict(row)


@router.get("/facets")
def facets(request: Request, filters: ProfileQuery):
    with request.app.state.public_engine.connect().execution_options(isolation_level="REPEATABLE READ") as db:
        epoch = one(db, "SELECT visibility_epoch FROM public_summary")["visibility_epoch"]
        key = (epoch, signature(filters.model_copy(update={"limit": 50})))
        content = request.app.state.facet_cache.get(key, lambda: query_facets(db, filters))
    return Response(content, media_type="application/json")


def query_facets(db, filters):
    sql, values = candidates(filters, datetime.now(UTC), facets=True)
    options = ", ".join(f"('{key}', to_jsonb({key}))" for key in FACET_KEYS)
    groups = ", ".join(f"({key})" for key in FACET_KEYS)
    columns = ", ".join(FACET_KEYS)
    output = {"version" if key == "solver_version" else key: [] for key in
              (*FACET_KEYS, "source", "scope", "suite")}
    for row in many(db, sql + f"""
        , grouped AS (
            SELECT {columns},count(*) AS count FROM chosen GROUP BY GROUPING SETS ({groups})
        ), counts AS (
            SELECT kind,value,count FROM grouped
            CROSS JOIN LATERAL (VALUES {options}) AS facet(kind,value) WHERE value IS NOT NULL
            UNION ALL
            SELECT kind,value,count(*) FROM chosen c
            CROSS JOIN LATERAL (VALUES ('source','sources'),('scope','scopes')) fields(kind,key)
            CROSS JOIN LATERAL jsonb_array_elements(c.quality->fields.key) value
            GROUP BY kind,value
        ), ranked AS (
            SELECT *, row_number() OVER (PARTITION BY kind ORDER BY count DESC,value) AS rank FROM counts
        ), suites AS (
            SELECT ce.suite AS value, ce.suite AS label, count(DISTINCT p.observation_id) AS count
            FROM chosen p JOIN catalog_entries ce ON ce.instance_id = p.instance_id
            JOIN experiments e ON e.id = p.experiment_id AND e.custom_suite_id IS NULL
            GROUP BY ce.suite
            UNION ALL
            SELECT e.custom_suite_id, e.payload#>>'{{custom_suite,name}}', count(DISTINCT p.observation_id)
            FROM chosen p JOIN experiments e ON e.id = p.experiment_id AND e.custom_suite_id IS NOT NULL
            GROUP BY e.custom_suite_id,e.payload#>>'{{custom_suite,name}}'
        )
        SELECT kind,value,count,NULL AS label,rank FROM ranked WHERE rank <= 100
        UNION ALL SELECT 'suite',to_jsonb(value),count,label,0 FROM suites
        ORDER BY kind,rank,label,value
    """, **values):
        kind = "version" if row["kind"] == "solver_version" else row["kind"]
        entry = {"value": row["value"], "count": row["count"]}
        if kind == "suite":
            entry["label"] = row["label"]
        output[kind].append(entry)
    return output


@router.get("/exports/{format}")
def export(request: Request, format: Literal["csv", "jsonl"], filters: ProfileQuery):
    filters = filters.model_copy(update={"cursor": None})
    with request.app.state.public_engine.connect() as db:
        rows, _, _, overflow = results(db, filters, request.app.state.settings.secret, export=True)
    if overflow:
        raise Problem(422, "export_limit", "Refine the filters or use a versioned dataset.")
    selection = filters.model_dump(mode="json", exclude_none=True, exclude={"limit", "cursor"})
    metadata = {"kind": "metadata", "selection": selection, "assessment_version": ASSESSMENT,
                "quality_version": QUALITY, "generated_at": wire_time(datetime.now(UTC))}
    if format == "jsonl":
        lines = [json_text(metadata), *(json_text(item(row)) for row in rows)]
        return attachment("\n".join(lines) + "\n", "miprism-observations.jsonl", "application/x-ndjson")
    output = io.StringIO(newline="")
    writer = csv.writer(output)
    columns = (
        "public_id", "experiment_id", "profile_id", "feature_id", "coverage", "feature_status", "obs_profile",
        "feature_registry", "metric_registry", "mode", "evidence", "instance_id", "instance", "solver", "version",
        "threads", "wall_time_s", "peak_memory_bytes", "status", "gap_kind", "gap_relative", "attempt_no",
        "reported_target_met", "published_at", "density", "binary_fraction", *sorted(L2_METRICS),
    )
    writer.writerow([*columns, "generated_at", "view", "quality_version", "filters"])
    for source in rows:
        row = item(source)
        row.update(**row["feature_summary"], **(row["quality"] or {}),
                   instance_id=row["instance"]["id"], instance=row["instance"]["name"],
                   version=row["solver"]["version"], solver=row["solver"]["name"],
                   gap_kind=row["gap"]["kind"], gap_relative=row["gap"].get("value"))
        writer.writerow([*(spreadsheet_value(row.get(key)) for key in columns),
                         metadata["generated_at"], filters.view, QUALITY, json_text(selection)])
    return attachment(output.getvalue(), "miprism-observations.csv", "text/csv")
