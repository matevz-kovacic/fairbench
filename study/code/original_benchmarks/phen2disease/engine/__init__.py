"""
Unit: original_benchmarks.phen2disease.engine
Layer: Subsystem
Purpose: Acquire pinned author scoring sources and verify their extraction contract.
Contract: No upstream import-time I/O executes; source bytes and extracted bodies
          are recorded. Engine data belongs to this original-benchmark study.
"""

from common import files

from .. import acquisition
from ..models import Resource
from . import native


def initialize(settings, study):
    specification = files.read_json(settings.catalogue)["engine"]
    directory = settings.directories.system / "engine"
    study.reporter.update("initialization", stage="pinned Phen2Disease scoring sources")
    sources = {}

    for name, artifact in specification["artifacts"].items():
        sources[name] = str(acquisition.obtain(artifact, directory / name))

    checks = native.inspect(sources)
    document = {**specification, "sources": sources, "native_contract": checks}
    manifest = directory / "manifest.json"
    files.write_json(manifest, document)
    files.write_json(study.directory / "engine.json", document)

    return Resource(directory, manifest)
