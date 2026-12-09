from dataclasses import replace
from importlib.resources import files
from pathlib import Path
from uuid import uuid4

from miprism.protocol.bundle import validate_bundle, write_bundle
from miprism.protocol.models import CatalogRef, Instance
from miprism.protocol.policy import public_catalog


def private_archive():
    return files("miprism").joinpath("protocol", "conformance", "synthetic-private.miprism.zip").read_bytes()


def public_snapshots():
    example = validate_bundle(private_archive()).snapshot
    ref, model = next((key, value) for key, value in public_catalog().items() if key[-1] == "binary-choice")
    suite, version, digest, name = ref
    identity, size = model
    instance = Instance(
        instance_id=identity, input_format="mps", name=name, uncompressed_bytes=size,
        catalog_refs=[CatalogRef(suite_id=suite, suite_version=version, manifest_digest=digest, entry_name=name)],
    )
    newer = replace(
        example,
        experiment=example.experiment.model_copy(update={
            "experiment_id": str(uuid4()), "label": "Protocol test experiment",
        }),
        instances=(instance,),
        tasks=tuple(item.model_copy(update={"instance_id": identity}) for item in example.tasks),
    )
    older = replace(newer, runs=newer.runs[:1], environments=tuple(
        env for env in newer.environments if env.environment_id == newer.runs[0].environment_id
    ))
    return older, newer


if __name__ == "__main__":
    import sys
    archive = Path(sys.argv[1])
    _, snapshot = public_snapshots()
    print(write_bundle(archive, snapshot, "public"))
