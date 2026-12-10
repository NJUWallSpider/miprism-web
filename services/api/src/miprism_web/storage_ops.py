"""Consistent backup and garbage collection for private publication files."""

import hashlib
import io
import json
import os
import shutil
import sys
import tarfile
import time
from pathlib import Path

from miprism_web.blob_store import HEX, SUFFIX
from miprism_web.db import json_text, many, query

LEASE = 93462916


def storage_lock(db, *, shared):
    function = "pg_advisory_xact_lock_shared" if shared else "pg_advisory_xact_lock"
    query(db, f"SELECT {function}(:lease)", lease=LEASE)


def inventory(db):
    return {(row["kind"], row["key"]) for row in many(db, """
        SELECT 'index' AS kind,bundle_id AS key FROM mbp12_packages
        UNION SELECT 'index',bundle_id FROM upload_sessions
        UNION SELECT 'blob',sha256 FROM blobs
        UNION SELECT 'release',file_sha256 FROM dataset_releases WHERE file_sha256 IS NOT NULL
    """)}


def snapshot(engine):
    """Hold the filesystem lease until the operator has copied the snapshot."""
    with engine.connect().execution_options(isolation_level="REPEATABLE READ", postgresql_readonly=True) as db:
        storage_lock(db, shared=True)
        print(query(db, "SELECT pg_export_snapshot()").scalar_one(), flush=True)
        print(json_text(sorted(inventory(db))), flush=True)
        sys.stdin.readline()


def backup_files(store, objects, destination):
    items = {}
    with tarfile.open(fileobj=destination, mode="w|") as archive:
        for kind, key in objects:
            path = str(store.path(kind, key).relative_to(store.root))
            with store.open(kind, key) as source:
                checksum = hashlib.file_digest(source, "sha256").hexdigest()
                info = tarfile.TarInfo(path)
                info.size = os.fstat(source.fileno()).st_size
                info.mode = 0o600
                source.seek(0)
                archive.addfile(info, source)
            items[path] = {"sha256": checksum, "bytes": info.size}
        manifest = json_text({"storage_schema": "0005", "files": items}).encode()
        info = tarfile.TarInfo("storage-manifest.json")
        info.size = len(manifest)
        info.mode = 0o600
        archive.addfile(info, io.BytesIO(manifest))


def restore_files(store, source):
    """Restore into an isolated volume and verify the complete inventory."""
    manifest = None
    observed = {}
    with tarfile.open(fileobj=source, mode="r|*") as archive, store.temporary() as name:
        scratch = Path(name) / "member"
        for member in archive:
            if not member.isfile() or member.name in observed:
                raise ValueError("Unexpected type or repeat entry in the backup.")
            with archive.extractfile(member) as content:
                if member.name == "storage-manifest.json":
                    if manifest is not None:
                        raise ValueError("Duplicate backup manifest.")
                    manifest = json.load(content)
                    continue
                key = Path(member.name)
                kind = key.parts[0]
                if kind not in SUFFIX:
                    raise ValueError("Unexpected publication file type in the backup.")
                digest = key.name.removesuffix(SUFFIX[kind])
                if not HEX.fullmatch(digest) or store.path(kind, digest).relative_to(store.root) != key:
                    raise ValueError("Invalid publication path in the backup.")
                with scratch.open("wb") as output:
                    shutil.copyfileobj(content, output, 128 * 1024)
                store.put(kind, digest, scratch)
                with store.open(kind, digest) as stored:
                    actual = hashlib.file_digest(stored, "sha256").hexdigest()
                    size = os.fstat(stored.fileno()).st_size
                observed[member.name] = {"sha256": actual, "bytes": size}
                scratch.unlink()
    if not manifest or manifest.get("storage_schema") != "0005" or manifest["files"] != observed:
        raise ValueError("The restored publication files differ from the backup manifest.")
    return len(observed)


def collect(db, store, *, apply=False, grace=24 * 3600):
    storage_lock(db, shared=False)
    query(db, "DELETE FROM upload_sessions WHERE receipt_id IS NULL AND expires_at < clock_timestamp()")
    query(db, """
        DELETE FROM blobs b WHERE b.validated_at < clock_timestamp() - interval '1 day'
        AND NOT EXISTS (SELECT 1 FROM upload_session_blobs s WHERE s.verified_sha256 = b.sha256)
        AND NOT EXISTS (SELECT 1 FROM receipt_blobs r WHERE r.sha256 = b.sha256)
        AND NOT EXISTS (SELECT 1 FROM observation_chunks c WHERE c.sha256 = b.sha256)
    """)
    valid = {store.path(kind, key) for kind, key in inventory(db)}
    old = time.time() - grace
    orphans = []
    for kind in SUFFIX:
        for path in (store.root / kind).rglob("*" + SUFFIX[kind]):
            if path not in valid and path.is_file() and not path.is_symlink() and path.stat().st_mtime < old:
                orphans.append(str(path.relative_to(store.root)))
                if apply:
                    path.unlink()
    return orphans
