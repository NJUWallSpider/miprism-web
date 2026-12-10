import asyncio
import hashlib
import json
import subprocess
import sys
import time
from collections import deque
from pathlib import Path
from tempfile import TemporaryDirectory

from fastapi import APIRouter, Header, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import JSONResponse
from pydantic import BaseModel

from miprism_web.auth import bearer, browser
from miprism_web.db import json_text, many, one, query
from miprism_web.errors import Problem, missing
from miprism_web.ingest import accept, find_receipt, receipt_card, receipt_document
from miprism_web.settings import MAX_UPLOAD, POLICY

router = APIRouter(prefix="/api/v1")
BUSY = {"Retry-After": "3"}


class UploadGate:
    def __init__(self):
        self.slots = asyncio.Semaphore(1)
        self.attempts: dict[str, deque[float]] = {}

    def check(self, account, host):
        now = time.monotonic()
        for key, times in list(self.attempts.items()):
            while times and now - times[0] > 60:
                times.popleft()
            if not times:
                del self.attempts[key]
        for key, limit in ((f"account-{account}", 20), (f"host-{host}", 40)):
            times = self.attempts.setdefault(key, deque())
            if len(times) >= limit or len(self.attempts) > 2048:
                raise Problem(429, "rate_limit", "Try the upload again in a minute.",
                              headers={"Retry-After": "60"})
            times.append(now)


def preflight(request: Request, media_type="application/zip", limit=MAX_UPLOAD):
    if not request.app.state.settings.uploads_enabled:
        raise Problem(503, "uploads_paused", "Contributions are temporarily paused.")
    if request.headers.get("content-type", "").partition(";")[0].strip().lower() != media_type:
        raise Problem(415, "content_type", f"Send an {media_type} body.")
    if request.headers.get("content-encoding", "identity").lower() != "identity":
        raise Problem(415, "content_encoding", "Send ZIP bytes using identity transfer encoding.")
    try:
        declared = int(request.headers.get("content-length", "0"))
    except ValueError as error:
        raise Problem(400, "content_length", "Invalid request length.") from error
    if declared < 0:
        raise Problem(400, "content_length", "Invalid request length.")
    if declared > limit:
        raise Problem(413, "limit", "The request exceeds the upload limit.")


async def save_body(request: Request, path: Path, limit=MAX_UPLOAD):
    size = 0
    try:
        async with asyncio.timeout(45):
            with path.open("wb") as output:
                async for chunk in request.stream():
                    size += len(chunk)
                    if size > limit:
                        raise Problem(413, "limit", "The request exceeds the upload limit.")
                    output.write(chunk)
    except TimeoutError:
        raise Problem(408, "upload_timeout", "The upload did not complete in 45 seconds.") from None
    if not size:
        raise Problem(400, "zip", "The upload is empty.")


def prepare(directory: Path):
    source = Path(__file__).resolve().parents[1]
    try:
        subprocess.run(
            [sys.executable, "-m", "miprism_web.validate_worker", str(directory)],
            cwd=directory, env={"PYTHONPATH": str(source), "PYTHONUTF8": "1"},
            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            timeout=22, check=True,
        )
        value = json.loads((directory / "validated.json").read_bytes())
    except subprocess.TimeoutExpired:
        raise Problem(413, "validation_budget", "Bundle validation exceeded its resource budget.") from None
    except subprocess.CalledProcessError as error:
        if error.returncode < 0:
            raise Problem(413, "validation_budget", "Bundle validation exceeded its resource budget.") from None
        raise Problem(503, "validation_unavailable", "Bundle validation is temporarily unavailable.",
                      headers=BUSY) from None
    except (OSError, ValueError):
        raise Problem(503, "validation_unavailable", "Bundle validation is temporarily unavailable.",
                      headers=BUSY) from None
    if "error" in value:
        error = value["error"]
        code = error["code"]
        status = 413 if code == "limit" else 400 if code.startswith("zip") else 422
        raise Problem(status, code, error["message"], detail={
            "file": error["file"], "line": error["line"], "pointer": error["pointer"],
        })
    return value


def receive(db_engine, owner, directory, content, version, origin):
    with db_engine.begin() as db:
        return accept(
            db, owner, content, (directory / "upload.zip").read_bytes(),
            (directory / "public.zip").read_bytes(), version, origin,
        )


@router.post("/bundles")
async def publish_zip(
    request: Request,
    identity: str = Header(default="", alias="Idempotency-Key"),
    consent: str = Header(default="", alias="Miprism-Consent-Version"),
):
    engine = request.app.state.engine

    def authenticate():
        with engine.connect() as db:
            return dict(bearer(db, request))

    owner = await run_in_threadpool(authenticate)
    preflight(request)
    gate = request.app.state.upload_gate
    gate.check(owner["id"], request.client.host)
    if gate.slots.locked():
        raise Problem(503, "validation_busy", "The upload validator is busy.", headers=BUSY)
    async with gate.slots:
        with TemporaryDirectory(prefix="miprism-") as path:
            directory = Path(path)
            await save_body(request, directory / "upload.zip")
            content = await run_in_threadpool(prepare, directory)
            if content["bundle_id"] != identity:
                raise Problem(422, "idempotency_key", "The key must match the validated bundle ID.")
            document, created = await run_in_threadpool(
                receive, engine, owner, directory, content, consent, request.app.state.settings.origin,
            )
    return JSONResponse(document, 201 if created else 200)


@router.get("/bundles/{bundle_id}")
def receipt(request: Request, bundle_id: str):
    with request.app.state.engine.connect() as db:
        owner = bearer(db, request)
        row = find_receipt(db, owner["id"], bundle_id)
    if row is None:
        raise missing()
    return receipt_document(row, request.app.state.settings.origin)


@router.get("/account/receipts")
def receipts(request: Request):
    with request.app.state.engine.connect() as db:
        owner = browser(db, request)
        rows = many(db, """
            SELECT r.*, e.client_id, e.payload->>'label' AS label, e.payload->'custom_suite' AS custom_suite,
                b.protocol_version, p.blobs, p.summary AS package_summary
            FROM receipts r JOIN experiments e ON r.experiment_id = e.id
            JOIN bundles b USING (bundle_id) LEFT JOIN mbp12_packages p USING (bundle_id)
            WHERE r.owner_id = :owner ORDER BY r.received_at DESC LIMIT 200
        """, owner=owner["id"])
    return {"items": [receipt_card(row, request.app.state.settings.origin) for row in rows]}


def stage_record(engine, owner, content, directory):
    from uuid import uuid4

    raw = (directory / "upload.zip").read_bytes()
    runs = content["runs"]
    summary = {
        "bundle_id": content["bundle_id"], "experiment": content["experiment"]["label"],
        "custom_suite": content["experiment"].get("custom_suite"),
        "planned": len(content["tasks"]), "attempted": len({row["task_id"] for row in runs}),
        "runs": len(runs), "environments": len(content["environments"]),
        "consent_version": POLICY, "zip_sha256": hashlib.sha256(raw).hexdigest(),
    }
    with engine.begin() as db:
        query(db, "DELETE FROM staged WHERE expires_at < now()")
        count = query(db, "SELECT count(*) FROM staged WHERE owner_id = :owner",
                      owner=owner["id"]).scalar_one()
        if count >= 3:
            raise Problem(429, "preview_limit", "Confirm a preview or wait for it to expire.")
        identifier = uuid4()
        query(db, """
            INSERT INTO staged (id, owner_id, bundle_id, summary, raw_zip, expires_at)
            VALUES (:id, :owner, :bundle, CAST(:summary AS jsonb), :raw, now() + interval '30 min')
        """, id=identifier, owner=owner["id"], bundle=content["bundle_id"],
              summary=json_text(summary), raw=raw)
    return {"id": identifier, **summary}


@router.post("/account/previews", status_code=201)
async def stage(request: Request):
    engine = request.app.state.engine

    def authenticate():
        with engine.connect() as db:
            return dict(browser(db, request, contributor=True, change=True))

    owner = await run_in_threadpool(authenticate)
    preflight(request)
    gate = request.app.state.upload_gate
    gate.check(owner["id"], request.client.host)
    if gate.slots.locked():
        raise Problem(503, "validation_busy", "The upload validator is busy.", headers=BUSY)
    async with gate.slots:
        with TemporaryDirectory(prefix="miprism-") as path:
            directory = Path(path)
            await save_body(request, directory / "upload.zip")
            content = await run_in_threadpool(prepare, directory)
            return await run_in_threadpool(stage_record, engine, owner, content, directory)


class Confirm(BaseModel):
    consent_version: str
    bundle_id: str


@router.post("/account/previews/{preview_id}")
async def confirm(request: Request, preview_id: str, confirmation: Confirm):
    from uuid import UUID

    try:
        identifier = UUID(preview_id)
    except ValueError:
        raise missing() from None
    engine = request.app.state.engine

    def read_preview():
        with engine.connect() as db:
            owner = dict(browser(db, request, contributor=True, change=True))
            row = one(db, """
                SELECT raw_zip, bundle_id FROM staged
                WHERE id = :id AND owner_id = :owner AND expires_at > now()
            """, id=identifier, owner=owner["id"])
        if row is None:
            raise missing()
        return owner, row

    owner, row = await run_in_threadpool(read_preview)
    if not request.app.state.settings.uploads_enabled:
        raise Problem(503, "uploads_paused", "Contributions are temporarily paused.")
    if confirmation.bundle_id != row["bundle_id"]:
        raise Problem(409, "preview_changed", "Review the selected snapshot before submitting.")
    gate = request.app.state.upload_gate
    gate.check(owner["id"], request.client.host)
    if gate.slots.locked():
        raise Problem(503, "validation_busy", "The upload validator is busy.", headers=BUSY)
    async with gate.slots:
        with TemporaryDirectory(prefix="miprism-") as path:
            directory = Path(path)
            (directory / "upload.zip").write_bytes(row["raw_zip"])
            content = await run_in_threadpool(prepare, directory)
            document, created = await run_in_threadpool(
                receive, engine, owner, directory, content, confirmation.consent_version,
                request.app.state.settings.origin,
            )
        def discard():
            with engine.begin() as db:
                query(db, "DELETE FROM staged WHERE id = :id AND owner_id = :owner",
                      id=identifier, owner=owner["id"])
        await run_in_threadpool(discard)
    return JSONResponse(document, 201 if created else 200)
