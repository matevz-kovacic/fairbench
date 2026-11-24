"""Pin author scripts and verify the scoring blocks used by the native adapter."""

from pathlib import Path

from common import files, verification
from .. import acquisition
from ..models import Engine
from . import kernels


def initialize(study_date, directory, resources):
    resource = resources["engine"]

    if resource["released_at"] > study_date.isoformat():
        raise ValueError("Pinned Phen2Disease implementation postdates the study cutoff")

    directory = Path(directory) / study_date.isoformat() / "engine"
    manifest = directory / "manifest.json"
    sources = {}

    if manifest.exists():
        record = files.read_json(manifest)

        if record["resource"] != resource:
            raise ValueError("Phen2Disease engine differs from the frozen source revision")

        for item in resource["files"]:
            source = Path(record["sources"][item["name"]]["path"])

            if not source.resolve().is_relative_to(directory.resolve()) or files.digest(source) != item["sha256"]:
                raise ValueError("Pinned Phen2Disease source changed")

            sources[item["name"]] = source

        return Engine(directory, manifest, sources, resource["commit"])

    for item in resource["files"]:
        sources[item["name"]] = acquisition.obtain(item, directory / "downloads")

    handle = Engine(directory, manifest, sources, resource["commit"])
    kernel_report = kernels.verify(handle)
    files.write_json(manifest, {"schema": 1, "resource": resource, "kernel_contract": kernel_report,
                               "sources": {name: verification.identity(path) for name, path in sources.items()},
                               "source_modified": False,
                               "adapter": "Compile the pinned native score, Lin and gene-maximum blocks; supply dated inputs through standard-library adapters."})

    return handle


def cleanup_plan(handle):
    return {"directories": [str(handle.directory)], "manifest": str(handle.manifest)}


def finalize(plan, data_root):
    for directory in plan["directories"]:
        files.remove_tree(directory, root=data_root)
