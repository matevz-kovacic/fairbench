"""
Unit: original_benchmarks.phen2gene.engine
Layer: Subsystem
Purpose: Acquire immutable author code and its pure Perl dependencies.
Contract: No algorithm edits. Extraction belongs to measurement workspaces.
"""

from common import files

from . import acquisition
from .models import Resource


def initialize(settings, study):
    directory = settings.directories.system / "engine"
    specification = files.read_json(settings.catalogue)["engine"]
    artifacts = {}

    for name, spec in specification["artifacts"].items():
        study.reporter.update("initialization", stage="author code: " + name)
        path = acquisition.obtain(spec, directory / name)
        artifacts[name] = {"path": str(path), **spec}

    manifest = directory / "manifest.json"
    files.write_json(manifest, {"artifacts": artifacts, "specification": specification})
    files.write_json(study.directory / "engine.json", files.read_json(manifest))

    return Resource(directory, manifest)
