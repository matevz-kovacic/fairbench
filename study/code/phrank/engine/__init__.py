"""Acquire the author's pinned source and load it without package-name collisions."""

import importlib.util
import sys
import tarfile
from contextlib import contextmanager
from pathlib import Path

from common import files, verification
from .. import acquisition, operations
from ..models import Engine


PACKAGE = "_fairbench_native_phrank"
MEMBERS = ("__init__.py", "utils.py")


def initialize(study_date, directory, resources):
    resource = resources["engine"]

    if resource["released_at"] > study_date.isoformat():
        raise ValueError("Pinned Phrank version was released after the study cutoff")

    directory = Path(directory) / study_date.isoformat() / "engine"
    manifest = directory / "manifest.json"
    package = directory / "native"
    handle = Engine(directory, manifest, package, resource["version"])

    if manifest.exists():
        record = files.read_json(manifest)

        if record["resource"] != resource or record["files"] != _inventory(package):
            raise ValueError("Phrank engine differs from its frozen source")

        return handle

    archive = acquisition.obtain(resource, directory / "downloads")

    with operations.workspace(directory, "source-") as work:
        prepared = work / "native"
        prepared.mkdir()

        with tarfile.open(archive) as source:
            for name in MEMBERS:
                member = source.getmember("phrank-" + resource["version"] + "/phrank/" + name)

                if not member.isfile() or member.size > 100000:
                    raise ValueError("Unexpected native Phrank source member")

                with source.extractfile(member) as reading:
                    (prepared / name).write_bytes(reading.read())

        if package.exists():
            files.remove_tree(package, root=directory)

        prepared.rename(package)

    files.write_json(manifest, {"schema": 1, "resource": resource, "archive": verification.identity(archive),
                               "files": _inventory(package), "source_modified": False,
                               "import_namespace": PACKAGE, "python": sys.version})

    return handle


@contextmanager
def load(handle):
    """The study package and upstream package are both named phrank; isolate imports."""
    if PACKAGE in sys.modules:
        raise ValueError("A native Phrank package is already loaded")

    # Review note: Avoid importing the wrapper instead of the ranker
    # Our coordinator is also named phrank. Give the verified upstream package
    # a private package namespace so its relative imports resolve to its own
    # utils.py; remove that namespace on exit before loading another model.
    spec = importlib.util.spec_from_file_location(PACKAGE, handle.package / "__init__.py",
                                                 submodule_search_locations=[str(handle.package)])
    module = importlib.util.module_from_spec(spec)
    sys.modules[PACKAGE] = module

    try:
        spec.loader.exec_module(module)
        yield module.Phrank

    finally:
        for name in tuple(sys.modules):
            if name == PACKAGE or name.startswith(PACKAGE + "."):
                del sys.modules[name]


def _inventory(directory):
    return {name: files.digest(directory / name) for name in MEMBERS}


def cleanup_plan(handle):
    return {"directories": [str(handle.directory)], "manifest": str(handle.manifest)}


def finalize(plan, data_root):
    for directory in plan["directories"]:
        files.remove_tree(directory, root=data_root)
