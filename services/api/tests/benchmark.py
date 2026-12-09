"""Measure a dedicated loopback API connected to the performance fixture."""

import asyncio
import json
import os
import statistics
import time
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import uuid4

import httpx
from fixtures import public_snapshots
from miprism.protocol.bundle import write_bundle
from miprism.protocol.models import CatalogRef, Instance, Task
from miprism.protocol.policy import public_catalog


def statistics_for(values):
    samples = sorted(values)
    return {
        "samples": len(samples),
        "p50_ms": round(statistics.median(samples), 1),
        "p95_ms": round(samples[(len(samples) * 95 + 99) // 100 - 1], 1),
    }


def package_240(path):
    _, original = public_snapshots()
    run = next(item for item in original.runs if item.result)
    environment = next(item for item in original.environments if item.environment_id == run.environment_id)
    config = original.configurations[0]
    instances = [
        Instance(
            instance_id=identity, name=name, input_format="mps", uncompressed_bytes=size,
            catalog_refs=[CatalogRef(suite_id=suite, suite_version=version,
                                     entry_name=name, manifest_digest=digest)],
        )
        for (suite, version, digest, name), (identity, size) in public_catalog().items()
        if suite == "miplib2017-v2"
    ]
    tasks = [Task(task_id=n, instance_id=item.instance_id, config_id=config.config_id, repetition=1)
             for n, item in enumerate(instances, 1)]
    runs = [run.model_copy(update={"task_id": task.task_id, "run_id": str(uuid4()), "attempt_no": 1})
            for task in tasks]
    snapshot = replace(
        original,
        experiment=original.experiment.model_copy(update={
            "task_count": len(tasks), "label": "Performance validation snapshot",
        }),
        instances=tuple(instances), tasks=tuple(tasks), runs=tuple(runs), environments=(environment,),
    )
    return write_bundle(path, snapshot, "public")


async def main():
    origin = os.getenv("MIPRISM_PERF_ORIGIN", "http://127.0.0.1:18090")
    assert origin.startswith("http://127.0.0.1:")
    async with httpx.AsyncClient(
        base_url=origin, timeout=40, limits=httpx.Limits(max_connections=20, max_keepalive_connections=20),
        headers={"Origin": origin},
    ) as client:
        start = (await client.get("/api/v1/runs")).raise_for_status().json()
        identifiers = [row["public_id"] for row in start["items"]]
        assert len(identifiers) == 50
        assert (await client.get("/api/v1/summary")).raise_for_status().json()["published_runs"] >= 1_000_000
        marker = start["next_cursor"]
        workloads = {
            "first_page": ["/api/v1/runs"],
            "filtered_page": ["/api/v1/runs?solver=highs&threads=1"],
            "next_page": ["/api/v1/runs?cursor=" + marker],
            "detail": ["/api/v1/runs/" + identity for identity in identifiers],
        }
        output = {}
        for name, paths in workloads.items():
            await client.get(paths[0])

            async def measure(i):
                begin = time.perf_counter()
                (await client.get(paths[i % len(paths)])).raise_for_status()
                return (time.perf_counter() - begin) * 1000

            times = []
            for start in range(0, 120, 20):
                times.extend(await asyncio.gather(*(measure(i) for i in range(start, start + 20))))
            output[name] = statistics_for(times)
        login = await client.post("/api/v1/auth/dev")
        assert login.status_code == 303
        account = (await client.get("/api/v1/account")).raise_for_status().json()
        token = (await client.post("/api/v1/account/tokens", json={"label": "Benchmark"},
                                   headers={"X-CSRF-Token": account["csrf_token"]})).raise_for_status().json()["token"]
        times = []
        with TemporaryDirectory() as scratch:
            file = Path(scratch) / "240.miprism.zip"
            for _ in range(12):
                identity = package_240(file)
                payload = file.read_bytes()
                begin = time.perf_counter()
                response = await client.post("/api/v1/bundles", content=payload, headers={
                    "Authorization": "Bearer " + token, "Content-Type": "application/zip",
                    "Idempotency-Key": identity, "Miprism-Consent-Version": "community-policy-v1",
                })
                assert response.status_code == 201, response.text
                assert response.json()["accepted"]["runs"] == 240
                times.append((time.perf_counter() - begin) * 1000)
        output["upload_240"] = statistics_for(times)
        print(json.dumps(output, indent=2))


if __name__ == "__main__":
    asyncio.run(main())
