from dataclasses import replace
from importlib.resources import as_file, files
from pathlib import Path
from uuid import uuid4
from zipfile import ZipFile

from miprism.protocol.bundle import validate_bundle, write_bundle
from miprism.protocol.chunks import chunk_name
from miprism.protocol.models import CatalogRef, CustomSuite, CustomSuiteExperiment, Instance
from miprism.protocol.package import INDEX, Disclosure, referenced, validate_exchange, write_index
from miprism.protocol.policy import custom_suite_digest, public_catalog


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


def package_fixture(path, *, prefix=None):
    """Public projection for exercising transport, separate from the pinned private sample."""
    source = files("miprism").joinpath("protocol", "conformance", "synthetic-observability.miprism-package.zip")
    with as_file(source) as filename, ZipFile(filename) as archive:
        template = validate_exchange(filename)
        original = template.snapshot
        instances = tuple(
            row.model_copy(update={"name": "custom-" + row.instance_id[7:19], "catalog_refs": []})
            for row in original.instances
        )
        label = "Observability contract"
        group = CustomSuite(name=label, manifest_digest=custom_suite_digest(label, instances))
        declaration = CustomSuiteExperiment(**original.experiment.model_dump(), custom_suite=group)
        runs = original.runs[:prefix]
        ids = {run.run_id for run in runs}
        environment_ids = {run.environment_id for run in runs}
        snapshot = replace(
            original, experiment=declaration, instances=instances, runs=runs,
            environments=tuple(row for row in original.environments if row.environment_id in environment_ids),
        )
        (path / "blobs").mkdir(parents=True)
        for obs, _, ref in referenced(template):
            if obs.run_id in ids:
                name = chunk_name(ref.sha256)
                (path / "blobs" / name).write_bytes(archive.read("blobs/" + name))
        write_index(
            path / INDEX, snapshot, "public", template.observation_plan, template.features,
            tuple(row for row in template.observations if row.run_id in ids), Disclosure(features=True, telemetry=True),
        )
    return validate_exchange(path)


if __name__ == "__main__":
    import sys
    archive = Path(sys.argv[1])
    _, snapshot = public_snapshots()
    print(write_bundle(archive, snapshot, "public"))
