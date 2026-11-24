"""
Unit: original_benchmarks.phen2gene.reference
Layer: Subsystem
Purpose: Acquire the exact released knowledge and original ranked outputs.
Contract: Archives stay compressed and are released by this owner after replay.
"""

from contextlib import contextmanager
from pathlib import Path
import zipfile

from common import files

from . import acquisition
from .models import Resource


def initialize(settings, patients, engine, study):
    directory = settings.directories.system / "reference"
    specification = files.read_json(settings.catalogue)["reference"]
    artifacts = {}

    for name in ("knowledge", "outputs"):
        study.reporter.update("initialization", stage="released " + name)
        spec = specification[name]
        path = acquisition.obtain(spec, directory / (name + ".zip"))
        artifacts[name] = {"path": str(path), **spec}

    manifest = directory / "manifest.json"
    files.write_json(manifest, artifacts)
    files.write_json(study.directory / "reference.json", artifacts)

    return Resource(directory, manifest)


@contextmanager
def opened(resource):
    specification = files.read_json(resource.manifest)
    paths = [resource.directory / (name + ".zip") for name in ("knowledge", "outputs")]

    for name, path in zip(("knowledge", "outputs"), paths):
        if Path(specification[name]["path"]).resolve() != path.absolute() or path.is_symlink():
            raise ValueError("Released archive is outside its owning reference directory")

    failure = None

    try:
        with zipfile.ZipFile(paths[0]) as knowledge, zipfile.ZipFile(paths[1]) as outputs:
            yield knowledge, outputs

    except BaseException as error:
        failure = error
        raise

    finally:
        # Retain manifests and download receipts; these payloads are no longer needed.
        files.delete_files(paths, failure=failure)
