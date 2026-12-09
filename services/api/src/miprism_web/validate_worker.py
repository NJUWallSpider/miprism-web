"""Decode an MBP ZIP in a bounded process and prepare a metadata-free archive."""

import json
import resource
import shutil
import sys
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile

from miprism.protocol.bundle import BundleError, BundleLimits, evaluate_policy, read_bundle
from miprism.protocol.canonical import wire_data
from miprism.protocol.models import PAYLOADS

from miprism_web.settings import MAX_EXPANDED, MAX_RUNS, MAX_TASKS, MAX_UPLOAD

SUFFIX = tuple(name.split(".")[0] for name in PAYLOADS)


def validate(directory: Path) -> None:
    source = directory / "upload.zip"
    result = directory / "validated.json"
    try:
        bundle = read_bundle(
            source, limits=BundleLimits(MAX_UPLOAD, MAX_EXPANDED, MAX_TASKS, MAX_RUNS),
        )
        if bundle.manifest.profile != "public":
            raise BundleError("private_profile", "Only a public MBP bundle can be contributed.")
        if not bundle.snapshot.runs:
            raise BundleError("empty_runs", "Include at least one terminal attempt.")
        evaluate_policy(bundle.snapshot, "public")
        with ZipFile(source) as uploaded, ZipFile(
            directory / "public.zip", "w", ZIP_DEFLATED, compresslevel=3,
        ) as clean:
            ordered = (*PAYLOADS, "manifest.json")
            for name in ordered:
                with uploaded.open(name) as member, clean.open(name, "w") as rewritten:
                    shutil.copyfileobj(member, rewritten, length=64 * 1024)
        objects = {
            name: [wire_data(row) for row in rows]
            for name, rows in zip(SUFFIX, bundle.snapshot.payloads(), strict=True)
        }
        objects["experiment"] = objects["experiment"][0]
        value = {"bundle_id": bundle.bundle_id, "manifest": wire_data(bundle.manifest), **objects}
    except BundleError as error:
        value = {"error": error.detail}
    with result.open("w", encoding="utf-8") as file:
        json.dump(value, file, ensure_ascii=False, separators=(",", ":"), allow_nan=False)


if __name__ == "__main__":
    resource.setrlimit(resource.RLIMIT_CPU, (15, 16))
    if sys.platform == "linux":
        resource.setrlimit(resource.RLIMIT_AS, (1024 * 1024 * 1024,) * 2)
    validate(Path(sys.argv[1]))
