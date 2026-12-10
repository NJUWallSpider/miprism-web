"""Bounded MBP 1.2 validation in a subprocess, using the Runner contract."""

import hashlib
import json
import resource
import shutil
import sys
from collections import Counter
from pathlib import Path
from types import SimpleNamespace
from zipfile import ZIP_DEFLATED, ZIP_STORED, ZipFile

from miprism.protocol.bundle import BundleError
from miprism.protocol.canonical import wire_data
from miprism.protocol.chunks import chunk_name, read_chunk
from miprism.protocol.observability import CHUNK_COMPRESSED_BYTES, ChunkRef
from miprism.protocol.package import (
    BLOB_NAME,
    INDEX,
    MEMBERS,
    bounded_zip,
    check_source,
    read_index,
    referenced,
    regular_zip_member,
    validate_blobs,
)

from miprism_web.blob_store import HEX, BlobStore
from miprism_web.errors import Problem
from miprism_web.quality import derive
from miprism_web.settings import MAX_BLOB_REFS, MAX_UPLOAD


def require_public(package, limit):
    if package.manifest.profile != "public":
        raise BundleError("private_profile", "Only a public MBP package can be contributed.")
    if not package.snapshot.runs:
        raise BundleError("empty_runs", "Include at least one terminal attempt.")
    refs = list(referenced(package))
    if len(refs) > MAX_BLOB_REFS or sum(ref.uncompressed_bytes for _, _, ref in refs) > limit:
        raise BundleError("limit", "The package exceeds the site's block reference or expansion budget.")
    return refs


def describe(package, refs):
    lookup = {run.run_id: run for run in package.snapshot.runs}
    configs = {config.config_id: config for config in package.snapshot.configurations}
    claims = {}
    for obs, stream, ref in refs:
        task = package.snapshot.tasks[lookup[obs.run_id].task_id - 1]
        config = configs[task.config_id]
        claim = {
            "run": obs.run_id, "stream": stream.kind, "reference": wire_data(ref),
            "solver": config.solver.name, "threads": config.request.threads,
        }
        if ref.sha256 in claims and claims[ref.sha256] != claim:
            raise BundleError("reference", "A chunk has incompatible declarations.")
        claims[ref.sha256] = claim
    summary = {
        "experiment": package.snapshot.experiment.label,
        "custom_suite": wire_data(package.snapshot.experiment).get("custom_suite"),
        "planned": len(package.snapshot.tasks), "attempted": len({row.task_id for row in lookup.values()}),
        "runs": len(lookup), "environments": len(package.snapshot.environments),
        "features": dict(Counter(row.status for row in package.features)),
        "coverage": dict(Counter(row.coverage for row in package.observations)),
        "disclosure": wire_data(package.manifest.disclosure),
        "observation_plan": wire_data(package.observation_plan),
        "sources": sorted({source for row in package.observations for stream in row.streams for source in stream.sources}),
        "scopes": sorted({entry.scope for row in package.observations
                          for entry in (*row.phase_summaries, *row.final_statistics)}),
        "outcomes": dict(Counter(run.execution.outcome for run in lookup.values())),
        "blobs": len(claims), "expanded_bytes": sum(ref.uncompressed_bytes for _, _, ref in refs),
        "index_bytes": package.index_bytes,
    }
    return {"bundle_id": package.bundle_id, "client_id": package.manifest.experiment_id,
            "claims": claims, "summary": summary}


def clean_index(source, target):
    with ZipFile(source) as original, ZipFile(target, "w", ZIP_DEFLATED, compresslevel=9) as clean:
        for name in (*MEMBERS, "manifest.json"):
            with original.open(name) as item, clean.open(name, "w") as output:
                shutil.copyfileobj(item, output, length=64 * 1024)
    if target.stat().st_size > MAX_UPLOAD:
        raise BundleError("limit", "The normalized index exceeds 16 MiB.")


def prepare_index(work, expanded):
    source = work / "upload"
    package = read_index(source.read_bytes())
    document = describe(package, require_public(package, expanded))
    clean_index(source, work / "index.zip")
    return document


def prepare_blob(work):
    claim = json.loads((work / "claim.json").read_bytes())
    ref = ChunkRef.model_validate(claim["reference"])
    config = SimpleNamespace(
        solver=SimpleNamespace(name=claim["solver"]), request=SimpleNamespace(threads=claim["threads"]),
    )
    for event in read_chunk((work / "upload").read_bytes(), ref, claim["run"], claim["stream"]):
        check_source(event.source, config, claim["run"])
    return {"expanded": ref.uncompressed_bytes}


def prepare_wrapper(work, expanded, compressed):
    with (work / "upload").open("rb") as handle, bounded_zip(handle) as archive:
        infos = archive.infolist()
        paths = {row.filename for row in infos}
        if len(paths) != len(infos) or len(infos) > MAX_BLOB_REFS + 1 or INDEX not in paths:
            raise BundleError("package_entries", "The portable package has invalid or duplicate members.")
        for info in infos:
            if info.filename == INDEX:
                ceiling = MAX_UPLOAD
            elif info.filename.startswith("blobs/") and BLOB_NAME.fullmatch(info.filename[6:]):
                ceiling = CHUNK_COMPRESSED_BYTES
            else:
                raise BundleError("package_entries", "The portable package contains an unexpected member.")
            if not regular_zip_member(info, {ZIP_STORED}) or info.file_size > ceiling:
                raise BundleError("package_entries", "Invalid member type or size in the portable package.")
        package = read_index(archive.read(INDEX))
        document = describe(package, require_public(package, expanded))
        if sum(info.file_size for info in infos) > compressed:
            raise BundleError("limit", "The package exceeds the site's compressed budget.")
        def read_member(name, limit):
            with archive.open("blobs/" + name) as item:
                return item.read(limit)

        validated = validate_blobs(
            package, {name[6:] for name in paths if name != INDEX},
            read_member,
        )
        (work / "original-index.zip").write_bytes(archive.read(INDEX))
        clean_index(work / "original-index.zip", work / "index.zip")
        for sha in document["claims"]:
            name = chunk_name(sha)
            with archive.open("blobs/" + name) as item, (work / name).open("wb") as output:
                shutil.copyfileobj(item, output, length=64 * 1024)
        document["summary"]["blob_bytes"] = validated.blob_bytes
        return document


def prepare_commit(work, storage, expanded, compressed):
    info = json.loads((work / "commit.json").read_bytes())
    store = BlobStore(Path(storage))
    with store.open("index", info["bundle_id"]) as file:
        index_bytes = file.read(MAX_UPLOAD + 1)
    package = read_index(index_bytes)
    refs = require_public(package, expanded)
    if package.bundle_id != info["bundle_id"]:
        raise Problem(503, "storage_integrity", "The stored index does not match the submission.")
    names = {chunk_name(key) for key in info["verified"]}
    if package.index_bytes + info["blob_bytes"] > compressed:
        raise BundleError("limit", "The package exceeds the site's compressed budget.")

    def contents(name, limit):
        key = name.removesuffix(".jsonl.zst")
        if not HEX.fullmatch(key):
            raise BundleError("reference", "Invalid stored block identity.")
        with store.open("blob", key) as handle:
            return handle.read(limit)

    package = validate_blobs(package, names, contents)
    result = describe(package, refs)
    result.pop("claims")
    result["summary"]["blob_bytes"] = package.blob_bytes
    snapshot = package.snapshot
    result.update(
        manifest=wire_data(package.manifest), index_sha256=hashlib.sha256(index_bytes).hexdigest(),
        experiment=wire_data(snapshot.experiment), observation_plan=wire_data(package.observation_plan),
    )
    for name in ("instances", "configurations", "tasks", "environments", "runs"):
        result[name] = [wire_data(row) for row in getattr(snapshot, name)]
    result["features"] = [wire_data(row) for row in package.features]
    result["observations"] = [wire_data(row) for row in package.observations]
    result["quality"] = derive(package, contents, CHUNK_COMPRESSED_BYTES + 1)
    result["summary"]["scopes"] = sorted({scope for item in result["quality"].values() for scope in item["scopes"]})
    return result


def main():
    resource.setrlimit(resource.RLIMIT_CPU, (20, 21))
    if sys.platform == "linux":
        resource.setrlimit(resource.RLIMIT_AS, (640 * 1024**2,) * 2)
    mode, folder, storage, expanded, compressed = sys.argv[1:]
    work = Path(folder)
    try:
        if mode == "index":
            result = prepare_index(work, int(expanded))
        elif mode == "blob":
            result = prepare_blob(work)
        elif mode == "wrapper":
            result = prepare_wrapper(work, int(expanded), int(compressed))
        elif mode == "commit":
            result = prepare_commit(work, storage, int(expanded), int(compressed))
        else:
            raise ValueError("Unknown validation mode.")
    except BundleError as exc:
        result = {"error": exc.detail}
    except Problem as exc:
        result = {"problem": exc.content["error"]}
    except (OSError, EOFError, RuntimeError, ValueError):
        result = {"problem": {"code": "package_entries", "message": "The package could not be opened safely."}}
    (work / "result.json").write_text(json.dumps(result, separators=(",", ":"), ensure_ascii=False), encoding="utf-8")


if __name__ == "__main__":
    main()
