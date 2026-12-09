import json
from importlib.resources import files

from miprism.protocol.policy import PUBLIC_SUITES, catalog_manifest_digest

from miprism_web.db import query


def seed(db):
    data = files("miprism").joinpath("data")
    for suite in PUBLIC_SUITES:
        document = json.loads(data.joinpath(f"{suite}.json").read_bytes())
        digest = "sha256:" + catalog_manifest_digest(document)
        instances = [
            {"id": "sha256:" + item["sha256"], "name": item["name"], "size": item["bytes"]}
            for item in document["instances"]
        ]
        query(db, """
            INSERT INTO catalog_instances (id, name, uncompressed_bytes)
            SELECT x.id, x.name, x.size
            FROM jsonb_to_recordset(CAST(:items AS jsonb)) AS x(id text, name text, size bigint)
            ON CONFLICT (id) DO NOTHING
        """, items=json.dumps(instances))
        source = document["source"]
        if suite == "smoke":
            source = "https://github.com/NJUWallSpider/miprism/tree/345e581/src/miprism/data/smoke"
        query(db, """
            INSERT INTO catalog_entries (suite, version, manifest_digest, name, instance_id, source)
            SELECT :suite, :version, :digest, x.name, x.id, :source
            FROM jsonb_to_recordset(CAST(:items AS jsonb)) AS x(id text, name text)
            ON CONFLICT DO NOTHING
        """, suite=suite, version=document["version"], digest=digest, source=source,
              items=json.dumps(instances))
