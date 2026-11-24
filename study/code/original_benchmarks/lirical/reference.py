"""
Unit: original_benchmarks.lirical.reference
Layer: Subsystem
Purpose: Acquire a pinned complete reference ontology and annotation pair.
Contract: The 2022 reference is a recovered comparison state, not the paper's
          unavailable October 2019 annotation file. Never substitute paper scores.
"""

from common import files

from . import acquisition
from .models import Resource


def initialize(settings, patients, engine, study):
    specification = files.read_json(settings.catalogue)["reference"]
    directory = settings.directories.system / "reference"
    paths = {}

    for name, artifact in specification["artifacts"].items():
        study.reporter.update("initialization", stage="recovered reference: " + name)
        paths[name] = str(acquisition.obtain(artifact, directory / name))

    manifest = directory / "manifest.json"
    document = {**specification, "paths": paths}
    files.write_json(manifest, document)
    files.write_json(study.directory / "reference.json", document)

    return Resource(directory, manifest)
