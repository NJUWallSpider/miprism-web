"""Exercise the private, isolated 100,000 Run and 10,000,000 event test deployment."""

import argparse
import asyncio
import hashlib
import json
import os
import time

import httpx
import zstandard
from benchmark import statistics_for
from miprism.protocol.canonical import canonical
from miprism.protocol.registries import FEATURE_REGISTRY_DIGEST, METRIC_REGISTRY_DIGEST
from psycopg.types.json import Jsonb
from sqlalchemy.engine import make_url

from miprism_web.blob_store import BlobStore
from miprism_web.db import connect, query
from miprism_web.settings import Settings


def seed():
    settings = Settings.from_environment()
    if not (make_url(settings.database_url).database or "").startswith("miprism_perf"):
        raise ValueError("Use a dedicated miprism_perf database.")
    engine = connect(settings)
    store = BlobStore(settings.storage)
    store.initialize()
    clock = "executor_monotonic_ns"
    def trace(count):
        return b"".join(canonical({
            "run_id": "RUN_IDENTIFIER", "seq": n, "elapsed_ns": (n - 1) * 3600 * 10**9 // (count - 1),
            "event": "progress", "phase": "search", "epoch": 0, "precision": "native", "scope": "global",
            "source": "highs.mip_callback", "stream": "progress",
            "metrics": {"bound.primal": {"kind": "finite", "value": count * 2 - n},
                        "bound.dual": {"kind": "finite", "value": n}, "work.nodes_processed": n * 60},
        }) + b"\n" for n in range(1, count + 1))

    data = trace(100)
    long_data = trace(5000)
    profiles = {
        "profile": "standard-v1", "clock": clock, "coverage": "complete", "coverage_reason": None,
        "solve_start_elapsed_ns": 0, "phase_summaries": [], "final_statistics": [], "missing_reasons": {},
        "registry_digest": METRIC_REGISTRY_DIGEST, "streams": [{
            "kind": "progress", "clock": clock, "records": 100, "coverage_end_elapsed_ns": 3600 * 10**9,
            "sources": ["highs.mip_callback"], "observed_count": 100, "coalesced_count": 0,
            "dropped_count": 0, "skipped_count": 0, "truncated": False,
        }],
    }
    with engine.begin() as db:
        if query(db, "SELECT count(*) FROM public_rows").scalar_one() != 100_000:
            raise ValueError("Seed performance.sql with attempts=1 first.")
        query(db, """
            UPDATE experiments SET protocol_family = '1.2';
            INSERT INTO observation_plans
                SELECT id,'{}', jsonb_build_object('feature_policy','extract','capabilities','[]'::jsonb),
                    jsonb_build_object('features',true,'telemetry',true)
                FROM experiments;
            INSERT INTO bundles
                SELECT 'sha256:' || md5(id::text) || md5(id::text),'1.2','{"protocol_version":"1.2"}'
                FROM experiments;
            INSERT INTO receipts (id,owner_id,experiment_id,bundle_id,consent_version,policy_version,
                attribution,state,published_at,tasks,runs,environments)
            SELECT id,owner_id,id,'sha256:' || md5(id::text) || md5(id::text),'community-policy-v1',1,
                'Isolated load test','published',clock_timestamp(),200,200,1 FROM experiments;
        """)
        query(db, """
            INSERT INTO run_profiles (id,experiment_id,run_id,public_id,digest,registry,coverage,jcs,payload)
                SELECT observation_id,experiment_id,run_id,observation_id,observation_id::text,:digest,
                    'complete','{}',CAST(:payload AS jsonb) FROM public_rows
        """, digest=METRIC_REGISTRY_DIGEST, payload=json.dumps(profiles))
        longest = query(db, """
            SELECT observation_id FROM public_rows ORDER BY published_at DESC,observation_id DESC LIMIT 1
        """).scalar_one()
        query(db, """
            UPDATE run_profiles SET payload = jsonb_set(jsonb_set(payload, '{streams,0,records}', '5000'),
                '{streams,0,observed_count}', '5000') WHERE id = :id
        """, id=longest)
        query(db, """
            INSERT INTO receipt_profiles SELECT experiment_id,id FROM run_profiles;
            INSERT INTO run_summary_v2 (profile_id,version,search_nodes,payload)
                SELECT id,'quality-v2',6000,
                    jsonb_build_object('mode','serial','sources',jsonb_build_array('highs.mip_callback'),
                        'scopes',jsonb_build_array('global'),'has_bounds',true)
                FROM run_profiles;
        """)
        query(db, """
            INSERT INTO feature_artifacts
                SELECT i.id,i.id,:digest,'complete','{}',
                    jsonb_build_object('features',jsonb_build_object('size.density',0.001,'vars.binary.fraction',0.25),
                                       'reader',jsonb_build_object('build_id','load-test'))
                FROM catalog_instances i
        """, digest=FEATURE_REGISTRY_DIGEST)
        query(db, """
            INSERT INTO experiment_features
                SELECT experiment_id,instance_id,instance_id,'complete','{}','{}' FROM experiment_instances;
            INSERT INTO receipt_features
                SELECT experiment_id,experiment_id,instance_id FROM experiment_features;
            INSERT INTO public_profile_rows
                SELECT p.id,r.id,r.bundle_id,r.published_at,t.instance_id,'complete'
                FROM run_profiles p JOIN receipts r ON r.experiment_id = p.experiment_id
                JOIN runs run ON run.experiment_id = p.experiment_id AND run.run_id = p.run_id
                JOIN tasks t ON t.experiment_id = run.experiment_id AND t.task_id = run.task_id;
        """)
        compressor = zstandard.ZstdCompressor(level=3, write_checksum=True, write_content_size=True)
        with engine.connect() as reader:
            # Existing L0 rows were committed by the SQL fixture.
            result = query(reader.execution_options(yield_per=1000),
                           "SELECT experiment_id,observation_id,run_id FROM public_rows ORDER BY observation_id")
            with result:
                for group in result.mappings().partitions(1000):
                    blobs, members = [], []
                    for row in group:
                        is_long = row["observation_id"] == longest
                        raw = (long_data if is_long else data).replace(b"RUN_IDENTIFIER", str(row["run_id"]).encode())
                        sha = hashlib.sha256(raw).hexdigest()
                        packed = compressor.compress(raw)
                        path = store.path("blob", sha)
                        path.parent.mkdir(exist_ok=True)
                        path.write_bytes(packed)
                        blobs.append((sha, len(packed), len(raw)))
                        members.append((row["observation_id"], "progress", 1, 5000 if is_long else 100,
                                        0, 3600 * 10**9, sha, Jsonb({})))
                    with db.connection.driver_connection.cursor() as cursor:
                        with cursor.copy("COPY blobs (sha256,stored_bytes,expanded_bytes) FROM STDIN") as copy:
                            for row in blobs:
                                copy.write_row(row)
                        with cursor.copy("""
                            COPY observation_chunks
                            (profile_id,stream,first_seq,last_seq,first_ns,last_ns,sha256,reference) FROM STDIN
                        """) as copy:
                            for row in members:
                                copy.write_row(row)
        query(db, "ANALYZE")
    print(json.dumps({"runs": 100_000, "profiles": 100_000, "events": 10_004_900}))


async def read_load():
    origin = os.environ["MIPRISM_PERF_ORIGIN"]
    if not origin.startswith("http://127.0.0.1:"):
        raise ValueError("Use a loopback load service.")
    async with httpx.AsyncClient(base_url=origin, timeout=40, limits=httpx.Limits(max_connections=20)) as client:
        first = (await client.get("/api/v1/observability/runs?limit=1")).raise_for_status().json()
        row = first["items"][0]
        profile = f'/api/v1/runs/{row["public_id"]}/profiles/{row["profile_id"]}'
        model = f'/api/v1/instances/{row["instance"]["id"]}/features/{row["feature_id"]}'
        paths = {
            "list": "/api/v1/observability/runs", "filtered_list": "/api/v1/observability/runs?solver=highs",
            "facets": "/api/v1/observability/facets", "run_profile": profile, "instance_profile": model,
            "one_hour_series": profile + "/series?to_ns=3600000000000&max_points=4000",
            "events": profile + "/events?limit=500",
        }
        output = {}
        for name, path in paths.items():
            cold = time.perf_counter()
            response = (await client.get(path)).raise_for_status()
            cold = (time.perf_counter() - cold) * 1000
            if name == "one_hour_series":
                series = response.json()["series"]
                assert series and all(line["observed_records"] == 5000 and line["returned_points"] <= 4000 for line in series)
            if name == "events":
                assert len(response.json()["items"]) == 500

            async def sample():
                start = time.perf_counter()
                (await client.get(path)).raise_for_status()
                return 1000 * (time.perf_counter() - start)

            measured = []
            for _ in range(4):
                measured.extend(await asyncio.gather(*(sample() for _ in range(20))))
            stats = statistics_for(measured)
            stats.update(p99_ms=round(sorted(measured)[-1], 1), first_ms=round(cold, 1))
            output[name] = stats
        print(json.dumps(output, indent=2))


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("operation", choices=["seed", "read"])
    if parser.parse_args().operation == "seed":
        seed()
    else:
        asyncio.run(read_load())
