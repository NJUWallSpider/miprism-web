"""Bounded trajectory queries and exact JSONL downloads."""

import hashlib
import json
import math
from collections import defaultdict
from functools import lru_cache
from typing import Annotated, Literal
from uuid import UUID

import zstandard
from fastapi import APIRouter, Query, Request
from fastapi.responses import JSONResponse, StreamingResponse
from miprism.protocol.observability import CHUNK_COMPRESSED_BYTES
from miprism.protocol.registries import METRIC_FIELDS
from pydantic import BaseModel, Field

from miprism_web.db import many
from miprism_web.errors import Problem, missing
from miprism_web.profiles import get_profile, provenance

router = APIRouter(prefix="/api/v1/runs/{public_id}/profiles/{profile_id}")
MAX_CLOCK = 2**53 - 1
MAX_WINDOW_BYTES = 32 * 1024**2
Kind = Literal["phases", "progress", "resources"]


class Window(BaseModel):
    stream: Kind = "progress"
    from_ns: int = Field(default=0, ge=0, le=MAX_CLOCK)
    to_ns: int = Field(default=MAX_CLOCK, ge=0, le=MAX_CLOCK)
    source: str | None = Field(default=None, max_length=64)
    scope: str | None = Field(default=None, max_length=64)
    precision: str | None = Field(default=None, max_length=64)
    epoch: int | None = Field(default=None, ge=0, le=MAX_CLOCK)


class EventWindow(Window):
    after_seq: int = Field(default=0, ge=0, le=MAX_CLOCK)
    event: str | None = Field(default=None, max_length=64)
    limit: int = Field(default=100, ge=1, le=500)


class SeriesWindow(Window):
    metric: list[str] = Field(default_factory=lambda: ["bound.primal", "bound.dual"], min_length=1, max_length=8)
    max_points: int = Field(default=1200, ge=200, le=4000)


def stream_context(db, public_id, profile_id, kind):
    profile = get_profile(db, public_id, profile_id)
    stream = next((item for item in profile["payload"]["streams"] if item["kind"] == kind), None)
    return profile, stream


def chunk_window(db, profile_id, kind, start, end, *, after_seq=0):
    return many(db, """
        SELECT c.sha256, c.reference, b.stored_bytes, b.expanded_bytes
        FROM observation_chunks c JOIN blobs b USING (sha256)
        WHERE c.profile_id = :id AND c.stream = :stream
        AND c.first_ns <= :hi AND c.last_ns >= :lo AND c.last_seq > :seq
        ORDER BY c.first_seq
    """, id=profile_id, stream=kind, lo=start, hi=end, seq=after_seq)


def decode(store, row):
    with store.open("blob", row["sha256"]) as chunk:
        packed = chunk.read(CHUNK_COMPRESSED_BYTES + 1)
    try:
        if len(packed) != row["stored_bytes"]:
            raise ValueError
        raw = zstandard.ZstdDecompressor().decompress(
            packed, max_output_size=row["expanded_bytes"], allow_extra_data=False,
        )
        if len(raw) != row["expanded_bytes"] or hashlib.sha256(raw).hexdigest() != row["sha256"]:
            raise ValueError
    except (ValueError, zstandard.ZstdError):
        raise Problem(503, "storage_integrity", "A stored trajectory block failed its integrity check.") from None
    return raw


def records(store, chunks, window, *, bounded=True):
    size = 0
    for row in chunks:
        size += row["expanded_bytes"]
        if bounded and size > MAX_WINDOW_BYTES:
            raise Problem(422, "window_budget", "Narrow the time window or download the raw stream.")
        for event in parsed_records(decode(store, row)):
            if not window.from_ns <= event["elapsed_ns"] <= window.to_ns:
                continue
            if any(getattr(window, key) is not None and event.get(key, 0) != getattr(window, key)
                   for key in ("source", "scope", "precision", "epoch")):
                continue
            yield event


@lru_cache(maxsize=8)
def parsed_records(decoded):
    return tuple(json.loads(line) for line in decoded.splitlines())


def response_info(profile, stream, window):
    return {
        "profile_id": str(profile["id"]), "clock": stream["clock"] if stream else profile["payload"]["clock"],
        "window": {"from_ns": window.from_ns, "to_ns": window.to_ns},
        "coverage": profile["coverage"], "coverage_reason": profile["payload"]["coverage_reason"],
        "coverage_end_elapsed_ns": stream["coverage_end_elapsed_ns"] if stream else None,
        "registry_digest": profile["registry"], "provenance": provenance(profile),
        "stream": {key: val for key, val in stream.items() if key != "chunks"} if stream else None,
    }


def validate_window(window):
    if window.from_ns > window.to_ns:
        raise Problem(422, "time_window", "The window start must precede its end.")


@router.get("/events")
def events(request: Request, public_id: UUID, profile_id: UUID, window: Annotated[EventWindow, Query()]):
    validate_window(window)
    with request.app.state.public_engine.connect() as db:
        profile, stream = stream_context(db, public_id, profile_id, window.stream)
        chunks = chunk_window(db, profile_id, window.stream, window.from_ns, window.to_ns,
                              after_seq=window.after_seq)
    items = []
    for event in records(request.app.state.storage, chunks, window):
        if event["seq"] <= window.after_seq or (window.event is not None and event["event"] != window.event):
            continue
        items.append(event)
        if len(items) > window.limit:
            break
    overflow = len(items) > window.limit
    return JSONResponse({**response_info(profile, stream, window), "items": items[:window.limit],
                         "next_seq": items[window.limit - 1]["seq"] if overflow else None})


def number(point):
    value = point[2]
    if isinstance(value, dict):
        value = value.get("value") if value.get("kind") == "finite" else None
    if isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value):
        return value
    return None


def downsample(points, limit, start, end):
    """Keep extremes, boundary and improvement events without averaging observations."""
    if len(points) <= limit:
        return points
    important = {0, len(points) - 1}
    buckets = defaultdict(list)
    previous = None
    for i, (time_ns, _, value, event) in enumerate(points):
        kind = value.get("kind", "value") if isinstance(value, dict) else "value"
        if kind != previous or event in {"incumbent", "dual_bound", "restart"}:
            important.add(i)
            if kind != previous and i:
                important.add(i - 1)
        previous = kind
        bucket = (time_ns - start) * max(1, limit // 5) // max(1, end - start)
        buckets[bucket].append(i)
    if len(important) > limit:
        chosen = sorted(important)
        return [points[chosen[i * (len(chosen) - 1) // (limit - 1)]] for i in range(limit)]
    rest = set()
    for items in buckets.values():
        rest.update((items[0], items[-1]))
        finite = [i for i in items if number(points[i]) is not None]
        if finite:
            rest.add(min(finite, key=lambda i: number(points[i])))
            rest.add(max(finite, key=lambda i: number(points[i])))
    candidates = sorted(rest - important)
    slots = limit - len(important)
    if len(candidates) > slots:
        candidates = [candidates[i * len(candidates) // slots] for i in range(slots)]
    return [points[i] for i in sorted(important.union(candidates))]


@router.get("/series")
def series(request: Request, public_id: UUID, profile_id: UUID, window: Annotated[SeriesWindow, Query()]):
    validate_window(window)
    if any(key not in METRIC_FIELDS for key in window.metric):
        raise Problem(422, "metric", "Select registered metric keys.")
    with request.app.state.public_engine.connect() as db:
        profile, stream = stream_context(db, public_id, profile_id, window.stream)
        chunks = chunk_window(db, profile_id, window.stream, window.from_ns, window.to_ns)
    info = response_info(profile, stream, window)
    groups, warnings = defaultdict(list), set()
    for event in records(request.app.state.storage, chunks, window):
        if event.get("warning"):
            warnings.add(event["warning"])
        for key in set(window.metric) & event["metrics"].keys():
            identity = (key, event["source"], event["scope"], event["precision"], event.get("epoch", 0))
            groups[identity].append((event["elapsed_ns"], event["seq"], event["metrics"][key], event["event"]))
        if len(groups) > 128:
            raise Problem(422, "window_series", "Select a shorter window or filter by source, scope or epoch.")
    result = []
    for (metric, source, scope, precision, epoch), points in sorted(groups.items()):
        sampled = downsample(points, window.max_points, window.from_ns, window.to_ns)
        result.append({
            "metric": metric, "source": source, "scope": scope, "precision": precision, "epoch": epoch,
            "clock": info["clock"], "objective_space": METRIC_FIELDS[metric].get("objective_space"),
            "points": [point[:3] for point in sampled], "observed_records": len(points),
            "returned_points": len(sampled), "downsampled": len(sampled) < len(points),
            "omitted_points": len(points) - len(sampled),
        })
    return JSONResponse({**info, "series": result, "warnings": sorted(warnings)})


@router.get("/download")
def download(request: Request, public_id: UUID, profile_id: UUID, stream: Kind = "progress"):
    with request.app.state.public_engine.connect() as db:
        _, listed = stream_context(db, public_id, profile_id, stream)
        chunks = chunk_window(db, profile_id, stream, 0, MAX_CLOCK)
    if listed is None:
        raise missing()
    store = request.app.state.storage
    for row in chunks:
        if store.size("blob", row["sha256"]) != row["stored_bytes"]:
            raise Problem(503, "storage_integrity", "A trajectory block differs from its stored size.")
    return StreamingResponse((decode(store, row) for row in chunks), media_type="application/x-ndjson",
                             headers={"Content-Disposition": f'attachment; filename="{profile_id}-{stream}.jsonl"'})
