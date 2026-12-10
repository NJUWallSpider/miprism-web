"""Measure real 240-attempt packages on a loopback-only benchmark service."""

import argparse
import asyncio
import json
import time
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import uuid4
from zipfile import ZipFile

import httpx
from benchmark import statistics_for
from miprism.protocol.package import Package, validate_exchange, write_index
from miprism.protocol.package_publish import PackageReceipt, Session


async def measure(origin, bundle, rounds, preload):
    if not origin.startswith("http://127.0.0.1:"):
        raise ValueError("Use a dedicated loopback benchmark service.")
    template = validate_exchange(bundle)
    if not isinstance(template, Package) or template.manifest.profile != "public" or len(template.snapshot.runs) != 240:
        raise ValueError("Use a real public MBP 1.2 package of 240 attempts.")
    async with httpx.AsyncClient(base_url=origin, timeout=38, headers={"Origin": origin},
                                 limits=httpx.Limits(max_connections=24)) as client:
        assert (await client.post("/api/v1/auth/dev")).status_code == 303
        account = (await client.get("/api/v1/account")).raise_for_status().json()
        csrf = {"X-CSRF-Token": account["csrf_token"]}
        consent = (await client.get("/api/v1/policy")).raise_for_status().json()["version"]
        token = (await client.post("/api/v1/account/tokens", headers=csrf,
                                   json={"label": "Isolated upload timing"})).raise_for_status().json()
        observed = {key: [] for key in ("browser_preview", "browser_commit", "index", "block", "commit", "commit_with_reads")}

        async def reads(done):
            async def lane():
                while not done.is_set():
                    (await client.get("/api/v1/observability/runs?limit=50")).raise_for_status()
                    await asyncio.sleep(0.02)
            await asyncio.gather(*(lane() for _ in range(20)))

        async def request(method, path, body, mime, bucket, base_headers):
            before = time.perf_counter()
            response = await client.request(method, path, content=body, headers={**base_headers, "Content-Type": mime})
            response.raise_for_status()
            observed[bucket].append(1000 * (time.perf_counter() - before))
            return response

        try:
            if preload:
                route = "/api/v1/account/package-previews"
                preview = await request("POST", route, bundle.read_bytes(), "application/zip", "browser_preview", csrf)
                info = preview.json()
                confirm = json.dumps({"bundle_id": template.bundle_id, "consent_version": consent}).encode()
                result = await request("POST", route + "/" + info["id"], confirm, "application/json",
                                       "browser_commit", csrf)
                receipt = PackageReceipt.model_validate(result.json())
                assert receipt.bundle_id == template.bundle_id and receipt.accepted.runs == 240
            with TemporaryDirectory() as name, ZipFile(bundle) as source:
                for attempt in range(rounds):
                    archive = Path(name) / f"{attempt}.zip"
                    experiment = template.snapshot.experiment.model_copy(update={"experiment_id": str(uuid4())})
                    bundle_id = write_index(
                        archive, replace(template.snapshot, experiment=experiment), "public", template.observation_plan,
                        template.features, template.observations, template.manifest.disclosure,
                    )
                    base = {
                        "Authorization": "Bearer " + token["token"], "Idempotency-Key": bundle_id,
                        "Miprism-Consent-Version": consent,
                    }
                    response = await request("POST", "/api/v1/bundles/sessions", archive.read_bytes(),
                                             "application/zip", "index", base)
                    session = Session.model_validate(response.json())
                    route = "/api/v1/bundles/sessions/" + session.upload_id
                    for digest in session.missing_blobs:
                        payload = source.read("blobs/" + digest + ".jsonl.zst")
                        await request("PUT", route + "/blobs/" + digest, payload, "application/zstd", "block", base)
                        await asyncio.sleep(0.125)
                    pressure = attempt % 2 == 1
                    end = asyncio.Event()
                    readers = asyncio.create_task(reads(end)) if pressure else None
                    try:
                        result = await request("POST", route + "/commit", b"{}", "application/json",
                                               "commit_with_reads" if pressure else "commit", base)
                    finally:
                        end.set()
                        if readers:
                            await readers
                    receipt = PackageReceipt.model_validate(result.json())
                    assert receipt.bundle_id == bundle_id and receipt.accepted.runs == 240
                    assert receipt.publication_state == "pending_review"
        finally:
            await client.delete("/api/v1/account/tokens/" + token["id"], headers=csrf)
        print(json.dumps({"bundle_id": template.bundle_id, "runs": len(template.snapshot.runs),
                          "blobs": template.blobs, "index_bytes": template.index_bytes,
                          "blob_bytes": template.blob_bytes, "expanded_blob_bytes": template.raw_blob_bytes,
                          **{key: statistics_for(value) for key, value in observed.items() if value}}, indent=2))


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("origin")
    parser.add_argument("bundle", type=Path)
    parser.add_argument("--rounds", type=int, default=4, choices=range(2, 7))
    parser.add_argument("--preload", action="store_true", help="Measure a browser import first, then reuse verified blocks.")
    args = parser.parse_args()
    asyncio.run(measure(args.origin, args.bundle, args.rounds, args.preload))
