"""Own local working copies for a batch of patient inputs, with no user setup.

Persistent inputs stay in the catalogue directory. Verified reference and source
copies live in the process's temporary filesystem, which is local to Docker.
Resources are acquired lazily so a fully cached run creates no working copies.
"""

import tempfile
from contextlib import ExitStack, contextmanager
from dataclasses import replace
from pathlib import Path

from common import files
from . import backgrounds


@contextmanager
def input_session(handle):
    stack = ExitStack()
    failure = None

    try:
        yield Preparation(handle, stack)

    except BaseException as error:
        failure = error
        raise

    finally:
        try:
            stack.close()

        except Exception as error:
            if failure is None:
                raise

            failure.add_note("Could not clean patient preparation resources: " + str(error))


class Preparation:
    def __init__(self, handle, stack):
        self.handle = handle
        self.stack = stack
        self.directory = None
        self._local = None
        self._inventory = None

    @property
    def local(self):
        if self._local is not None:
            return self._local

        dependencies = files.read_json(self.handle.manifest)["dependencies"]
        directory = Path(self.stack.enter_context(tempfile.TemporaryDirectory(prefix="fairbench-patients-")))
        sources = {"reference": self.handle.reference, "reference_index": Path(str(self.handle.reference) + ".fai"),
                   "backgrounds_repository": self.handle.backgrounds_repository, "backgrounds_vcfs": self.handle.backgrounds_vcfs}
        names = {"reference": "reference.fa", "reference_index": "reference.fa.fai",
                 "backgrounds_repository": "repository.tar.gz", "backgrounds_vcfs": "vcfs.tar"}
        copied = {}

        for name, source in sources.items():
            identity = dependencies[name]

            if Path(identity["path"]).resolve() != source.resolve() or source.stat().st_size != identity["bytes"]:
                raise ValueError("Patient preparation source differs from its catalogue: " + name)

            copied[name] = directory / names[name]
            files.copy_atomic(source, copied[name], expected_sha256=identity["sha256"])

        self.directory = directory
        self._local = replace(self.handle, reference=copied["reference"],
                              backgrounds_repository=copied["backgrounds_repository"], backgrounds_vcfs=copied["backgrounds_vcfs"])

        return self._local

    @property
    def inventory(self):
        if self._inventory is None:
            self._inventory = backgrounds.inventory(self.local)

        return self._inventory
