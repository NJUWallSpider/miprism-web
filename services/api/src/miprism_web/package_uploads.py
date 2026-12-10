"""Resumable MBP 1.2 transport shared by CLI and browser contributions."""

import asyncio
import json
import subprocess
import sys
import time
from contextlib import asynccontextmanager
from pathlib import Path
from uuid import UUID, uuid4

from fastapi import APIRouter, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import JSONResponse
from miprism.protocol.chunks import chunk_name
from miprism.protocol.observability import CHUNK_COMPRESSED_BYTES
from miprism.protocol.package import EXPANDED_BLOBS, PACKAGE_BYTES

from miprism_web.auth import bearer, browser
from miprism_web.blob_store import HEX
from miprism_web.db import json_text, many, one, query
from miprism_web.errors import Problem, missing
from miprism_web.ingest import find_receipt, lock, receipt_document
from miprism_web.package_ingest import accept_package
from miprism_web.settings import (
    MAX_BROWSER_PACKAGE,
    MAX_EXPANDED,
    MAX_RUNS,
    MAX_TASKS,
    MAX_UPLOAD,
    POLICY,
)
from miprism_web.storage_ops import storage_lock
from miprism_web.uploads import BUSY, Confirm, preflight, save_body

router = APIRouter(prefix="/api/v1")
SESSIONS = "/bundles/sessions"
PREVIEWS = "/account/package-previews"
TTL = "LEAST(clock_timestamp() + interval '24 hours', created_at + interval '7 days')"


class PackageGate:
    def __init__(self):
        self.slots = asyncio.Semaphore(2)
        self.buckets = {}

    def check(self, account, operation):
        rate, burst = {"index": (10 / 60, 10), "blob": (8, 16), "commit": (6 / 60, 6)}[operation]
        now = time.monotonic()
        key = (account, operation)
        previous, last = self.buckets.get(key, (burst, now))
        remaining = min(burst, previous + (now - last) * rate)
        if remaining < 1:
            raise Problem(429, "rate_limit", "The package upload request rate is limited.",
                          headers={"Retry-After": str(min(5, max(1, int(1 / rate))))})
        if len(self.buckets) > 4096:
            self.buckets = {item: value for item, value in self.buckets.items() if now - value[1] < 120}
            if len(self.buckets) > 4096:
                raise Problem(503, "validation_busy", "The package validator is busy.", headers=BUSY)
        self.buckets[key] = remaining - 1, now

    @asynccontextmanager
    async def limit(self, owner, operation):
        self.check(owner["id"], operation)
        if self.slots.locked():
            raise Problem(503, "validation_busy", "The package validator is busy.", headers=BUSY)
        async with self.slots:
            yield


def budgets(settings):
    return {
        "index_bytes": MAX_UPLOAD, "index_expanded_bytes": MAX_EXPANDED,
        "tasks": MAX_TASKS, "attempts": MAX_RUNS, "blob_bytes": CHUNK_COMPRESSED_BYTES,
        "package_bytes": min(settings.package_bytes, PACKAGE_BYTES),
        "expanded_blob_bytes": min(settings.expanded_blob_bytes, EXPANDED_BLOBS),
    }


def enabled(settings):
    return settings.uploads_enabled and settings.mbp12_enabled


@router.get("/bundles/capabilities")
def capabilities(request: Request):
    settings = request.app.state.settings
    result = {"protocol_versions": ["1.0", "1.1"]}
    if enabled(settings):
        result["protocol_versions"].append("1.2")
        result["mbp_1_2"] = budgets(settings)
    return result


def permit(settings):
    if not enabled(settings):
        raise Problem(503, "package_uploads_paused", "MBP 1.2 contributions are temporarily paused.", headers=BUSY)


def headers(request, identity=None, consent=None):
    given = request.headers.get("idempotency-key", identity or "")
    version = request.headers.get("miprism-consent-version", consent or "")
    if not (given.startswith("sha256:") and HEX.fullmatch(given[7:])):
        raise Problem(422, "idempotency_key", "Supply the frozen Bundle ID.")
    if version != POLICY:
        raise Problem(403, "consent_required", "Confirm the current publication policy version.")
    return given, version


async def authenticate(request, *, web=False):
    def find():
        with request.app.state.engine.connect() as db:
            if web:
                return dict(browser(db, request, contributor=True, change=True))
            return dict(bearer(db, request))

    return await run_in_threadpool(find)


def run_worker(state, work, mode):
    source = Path(__file__).resolve().parents[1]
    limits = budgets(state.settings)
    args = [sys.executable, "-m", "miprism_web.package_worker", mode, str(work), str(state.storage.root),
            str(limits["expanded_blob_bytes"]), str(limits["package_bytes"])]
    try:
        process = subprocess.run(
            args, cwd=work, env={"PYTHONPATH": str(source), "PYTHONUTF8": "1"},
            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=22,
        )
        if process.returncode < 0:
            raise Problem(413, "validation_budget", "The package exceeded the validation budget.")
        process.check_returncode()
        data = json.loads((work / "result.json").read_bytes())
    except subprocess.TimeoutExpired:
        raise Problem(413, "validation_budget", "The package exceeded the validation budget.") from None
    except (OSError, ValueError, subprocess.CalledProcessError):
        raise Problem(503, "validation_unavailable", "The package validator is unavailable.", headers=BUSY) from None
    if "error" in data:
        error = data["error"]
        code = error["code"]
        status = 413 if code == "limit" else 400 if code in {"zip", "zip_entries", "package_entries"} else 422
        raise Problem(status, code, error["message"],
                      detail={k: error[k] for k in ("file", "line", "pointer")})
    if "problem" in data:
        error = data["problem"]
        raise Problem(503 if error["code"] == "storage_integrity" else 400, error["code"], error["message"])
    return data


def own_session(db, identifier, owner_id, identity=None, *, preview=False, update=False):
    row = one(db, """
        SELECT * FROM upload_sessions WHERE id = :id AND owner_id = :owner
            AND (receipt_id IS NOT NULL OR expires_at > clock_timestamp())
    """ + (" FOR UPDATE" if update else ""), id=identifier, owner=owner_id)
    if row is None or (preview and not row["preview"]):
        raise missing()
    if identity is not None and row["bundle_id"] != identity:
        raise Problem(409, "idempotency_key", "The session belongs to a different frozen Bundle.")
    return row


def missing_blobs(db, identifier):
    return [row["sha256"] for row in many(db, """
        SELECT sha256 FROM upload_session_blobs WHERE upload_id = :id AND verified_sha256 IS NULL ORDER BY sha256
    """, id=identifier)]


def remember_blob(db, state, identifier, sha, claim, path):
    lock(db, f"blob:{sha}")
    size = state.storage.put("blob", sha, path)
    query(db, """
        INSERT INTO blobs (sha256,stored_bytes,expanded_bytes) VALUES (:sha,:size,:expanded)
        ON CONFLICT DO NOTHING
    """, sha=sha, size=size, expanded=claim["reference"]["uncompressed_bytes"])
    query(db, """
        UPDATE upload_session_blobs SET verified_sha256 = :sha WHERE upload_id = :id AND sha256 = :sha
    """, id=identifier, sha=sha)


def check_compressed(db, state, session):
    size = query(db, """
        SELECT COALESCE(sum(b.stored_bytes),0) FROM upload_session_blobs c
        JOIN blobs b ON b.sha256 = c.verified_sha256 WHERE c.upload_id = :id
    """, id=session["id"]).scalar_one()
    if size + session["index_bytes"] > budgets(state.settings)["package_bytes"]:
        raise Problem(413, "limit", "The package exceeds the compressed site budget.")
    return size


def create_session(state, owner, content, work, version, *, web=False):
    owner_id, bundle = owner["id"], content["bundle_id"]
    with state.engine.begin() as db:
        storage_lock(db, shared=True)
        lock(db, f"bundle:{owner_id}:{bundle}")
        prior = find_receipt(db, owner_id, bundle)
        if prior is not None:
            return receipt_document(prior, state.settings.origin), False
        lock(db, "package:reservations")
        query(db, "DELETE FROM upload_sessions WHERE receipt_id IS NULL AND expires_at <= clock_timestamp()")
        session = one(db, """
            SELECT * FROM upload_sessions WHERE owner_id = :owner AND bundle_id = :bundle FOR UPDATE
        """, owner=owner_id, bundle=bundle)
        if session is None:
            count = query(db, """
                SELECT count(*) FROM upload_sessions WHERE owner_id = :owner AND receipt_id IS NULL
            """, owner=owner_id).scalar_one()
            if count >= 3:
                raise Problem(429, "session_limit", "Use an existing upload or wait for it to expire.")
            reserved = query(db, """
                SELECT COALESCE(sum(reserved_bytes),0) FROM upload_sessions WHERE receipt_id IS NULL
            """).scalar_one()
            claim_limit = content["summary"]["index_bytes"] + CHUNK_COMPRESSED_BYTES * len(content["claims"])
            reservation = min(claim_limit, budgets(state.settings)["package_bytes"])
            if state.storage.free_bytes() < reserved + reservation + state.settings.storage_reserve:
                raise Problem(503, "storage_capacity", "Package storage has reached its reservation limit.", headers=BUSY)
            size = state.storage.put("index", bundle, work / "index.zip")
            identifier = uuid4()
            session = one(db, """
                INSERT INTO upload_sessions (id,owner_id,bundle_id,client_id,consent_version,index_bytes,
                    reserved_bytes,summary,preview,expires_at)
                VALUES (:id,:owner,:bundle,:client,:consent,:size,:reserved,CAST(:summary AS jsonb),
                    :preview,clock_timestamp() + interval '24 hours')
                RETURNING *
            """, id=identifier, owner=owner_id, bundle=bundle, client=content["client_id"], consent=version,
                  size=size, reserved=reservation, summary=json_text(content["summary"]), preview=web)
            claims = [{"sha256": key, "claim": value} for key, value in content["claims"].items()]
            query(db, """
                INSERT INTO upload_session_blobs (upload_id,sha256,claim,verified_sha256)
                SELECT :id, x.sha256, x.claim,
                    CASE WHEN EXISTS (
                        SELECT 1 FROM receipt_blobs rb JOIN receipts r ON r.id = rb.receipt_id
                        WHERE rb.sha256 = x.sha256 AND r.owner_id = :owner
                    ) THEN x.sha256 END
                FROM jsonb_to_recordset(CAST(:refs AS jsonb)) AS x(sha256 text,claim jsonb)
            """, id=identifier, owner=owner_id, refs=json_text(claims))
            created = True
        else:
            created = False
            identifier = session["id"]
            if session["consent_version"] != version:
                raise Problem(403, "consent_required", "The upload uses a different policy version.")
        if web:
            for sha, claim in sorted(content["claims"].items()):
                remember_blob(db, state, identifier, sha, claim, work / chunk_name(sha))
            check_compressed(db, state, session)
        query(db, f"""
            UPDATE upload_sessions SET expires_at = {TTL}, preview = preview OR :preview WHERE id = :id
        """, id=identifier, preview=web)
        if web:
            return {"id": str(identifier), "bundle_id": bundle, "protocol_version": "1.2",
                    "consent_version": version, **content["summary"]}, created
        return {"upload_id": str(identifier), "bundle_id": bundle,
                "missing_blobs": missing_blobs(db, identifier)}, created


def get_blob_claim(state, owner, identifier, identity, version, sha):
    with state.engine.connect() as db:
        session = own_session(db, identifier, owner["id"], identity)
        if session["consent_version"] != version:
            raise Problem(403, "consent_required", "The upload uses a different policy version.")
        row = one(db, """
            SELECT claim FROM upload_session_blobs WHERE upload_id = :id AND sha256 = :sha
        """, id=identifier, sha=sha)
        if row is not None:
            return row["claim"]
        if session["receipt_id"] is not None and one(db, """
            SELECT sha256 FROM receipt_blobs WHERE receipt_id = :receipt AND sha256 = :sha
        """, receipt=session["receipt_id"], sha=sha):
            return None
        raise missing()


def attach_blob(state, owner, identifier, identity, sha, claim, path):
    with state.engine.begin() as db:
        storage_lock(db, shared=True)
        session = own_session(db, identifier, owner["id"], identity, update=True)
        if session["receipt_id"] is None:
            mark = one(db, """
                SELECT c.verified_sha256, b.stored_bytes
                FROM upload_session_blobs c LEFT JOIN blobs b ON b.sha256 = c.sha256
                WHERE c.upload_id = :id AND c.sha256 = :sha
            """, id=identifier, sha=sha)
            if mark is None:
                raise missing()
            if mark["verified_sha256"] is None:
                lock(db, f"blob:{sha}")
                remaining = budgets(state.settings)["package_bytes"] - session["index_bytes"] - check_compressed(db, state, session)
                if (mark["stored_bytes"] or path.stat().st_size) > remaining:
                    raise Problem(413, "limit", "The package exceeds the compressed site budget.")
            remember_blob(db, state, identifier, sha, claim, path)
            check_compressed(db, state, session)
            query(db, f"UPDATE upload_sessions SET expires_at = {TTL} WHERE id = :id", id=identifier)


def commit_session(state, owner, identifier, identity, version, *, web=False):
    owner_id = owner["id"]
    with state.engine.begin() as db:
        session = own_session(db, identifier, owner_id, identity, preview=web, update=True)
        if session["consent_version"] != version:
            raise Problem(403, "consent_required", "The upload uses a different policy version.")
        prior = find_receipt(db, owner_id, identity)
        if prior is not None:
            return receipt_document(prior, state.settings.origin), False
        absent = missing_blobs(db, identifier)
        if absent:
            raise Problem(409, "missing_blobs", "Upload all referenced blocks before committing.",
                          detail={"missing_count": len(absent)})
        size = check_compressed(db, state, session)
        verified = [row["sha256"] for row in many(db, """
            SELECT sha256 FROM upload_session_blobs WHERE upload_id = :id ORDER BY sha256
        """, id=identifier)]
        query(db, f"UPDATE upload_sessions SET expires_at = {TTL} WHERE id = :id", id=identifier)
    with state.storage.temporary() as name:
        work = Path(name)
        (work / "commit.json").write_text(json_text({"bundle_id": identity, "verified": verified, "blob_bytes": size}))
        content = run_worker(state, work, "commit")
    with state.engine.begin() as db:
        storage_lock(db, shared=True)
        lock(db, f"bundle:{owner_id}:{identity}")
        own_session(db, identifier, owner_id, identity, preview=web, update=True)
        receipt, created = accept_package(db, owner, content, version, state.settings.origin)
        query(db, """
            INSERT INTO receipt_blobs (receipt_id,sha256)
            SELECT :receipt, unnest(CAST(:refs AS text[])) ON CONFLICT DO NOTHING
        """, receipt=receipt["receipt_id"], refs=verified)
        query(db, """
            UPDATE upload_sessions SET receipt_id = :receipt, reserved_bytes = 0 WHERE id = :id
        """, receipt=receipt["receipt_id"], id=identifier)
        query(db, "DELETE FROM upload_session_blobs WHERE upload_id = :id", id=identifier)
    return receipt, created


@router.post(SESSIONS)
async def start(request: Request):
    state = request.app.state
    owner = await authenticate(request)
    permit(state.settings)
    preflight(request)
    identity, version = headers(request)
    async with state.package_gate.limit(owner, "index"):
        with state.storage.temporary() as name:
            work = Path(name)
            await save_body(request, work / "upload")
            content = await run_in_threadpool(run_worker, state, work, "index")
            if content["bundle_id"] != identity:
                raise Problem(422, "idempotency_key", "The key must match the validated Bundle ID.")
            response, created = await run_in_threadpool(create_session, state, owner, content, work, version)
    return JSONResponse(response, 201 if created else 200)


@router.put(SESSIONS + "/{upload_id}/blobs/{sha256}")
async def upload_blob(request: Request, upload_id: UUID, sha256: str):
    state = request.app.state
    owner = await authenticate(request)
    permit(state.settings)
    preflight(request, "application/zstd", CHUNK_COMPRESSED_BYTES)
    identity, version = headers(request)
    if not HEX.fullmatch(sha256):
        raise missing()
    claim = await run_in_threadpool(get_blob_claim, state, owner, upload_id, identity, version, sha256)
    if claim is None:
        return JSONResponse({"stored": True})
    async with state.package_gate.limit(owner, "blob"):
        with state.storage.temporary() as name:
            work = Path(name)
            await save_body(request, work / "upload", CHUNK_COMPRESSED_BYTES)
            (work / "claim.json").write_text(json_text(claim))
            await run_in_threadpool(run_worker, state, work, "blob")
            await run_in_threadpool(attach_blob, state, owner, upload_id, identity, sha256, claim, work / "upload")
    return JSONResponse({"stored": True})


@router.post(SESSIONS + "/{upload_id}/commit")
async def commit(request: Request, upload_id: UUID):
    state = request.app.state
    owner = await authenticate(request)
    permit(state.settings)
    preflight(request, "application/json", 1_024)
    identity, version = headers(request)
    async with state.package_gate.limit(owner, "commit"):
        with state.storage.temporary() as name:
            body = Path(name) / "body"
            await save_body(request, body, 1_024)
            try:
                empty = json.loads(body.read_bytes()) == {}
            except ValueError:
                empty = False
            if not empty:
                raise Problem(422, "commit_body", "Send an empty JSON object.")
        response, created = await run_in_threadpool(commit_session, state, owner, upload_id, identity, version)
    return JSONResponse(response, 201 if created else 200)


@router.post(PREVIEWS)
async def preview_package(request: Request):
    state = request.app.state
    owner = await authenticate(request, web=True)
    permit(state.settings)
    preflight(request, limit=MAX_BROWSER_PACKAGE)
    async with state.package_gate.limit(owner, "index"):
        with state.storage.temporary() as name:
            work = Path(name)
            await save_body(request, work / "upload", MAX_BROWSER_PACKAGE)
            content = await run_in_threadpool(run_worker, state, work, "wrapper")
            response, created = await run_in_threadpool(create_session, state, owner, content, work, POLICY, web=True)
    return JSONResponse(response, 201 if created else 200)


@router.post(PREVIEWS + "/{upload_id}")
async def confirm_package(request: Request, upload_id: UUID, confirmation: Confirm):
    state = request.app.state
    owner = await authenticate(request, web=True)
    permit(state.settings)
    identity, version = headers(request, confirmation.bundle_id, confirmation.consent_version)
    async with state.package_gate.limit(owner, "commit"):
        response, created = await run_in_threadpool(commit_session, state, owner, upload_id, identity, version, web=True)
    return JSONResponse(response, 201 if created else 200)
