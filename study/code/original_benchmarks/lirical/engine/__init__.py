"""
Unit: original_benchmarks.lirical.engine
Layer: Subsystem
Purpose: Acquire the original executable and compile its thin invocation bridge.
Contract: No scoring equations are replaced. Compilation work is locally owned;
          the resulting class and jar have recorded identities.
"""

import subprocess
from pathlib import Path

from common import files

from .. import acquisition
from ..models import Resource


def initialize(settings, study):
    # Phase 1: Acquire the pinned original executable.
    specification = files.read_json(settings.catalogue)["engine"]
    directory = settings.directories.system / "engine"
    study.reporter.update("initialization", stage="original LIRICAL v1.0.0 executable")
    executable = acquisition.obtain(specification["artifact"], directory / "LIRICAL.jar")

    # Phase 2: Compile the bridge into a temporary owner workspace before publishing.
    source = Path(__file__).with_name("OriginalLirical.java")
    target = directory / "classes" / "OriginalLirical.class"

    with acquisition.workspace(directory, "compile-") as work:
        subprocess.run(["javac", "-proc:none", "--release", "11", "-cp", str(executable), "-d", str(work), str(source)], check=True, timeout=120, capture_output=True)

        with files.atomic_file(target) as temporary:
            temporary.write_bytes((work / target.name).read_bytes())

    # Phase 3: Publish explicit software resources and reproducibility evidence.
    manifest = directory / "manifest.json"
    java = subprocess.run(["java", "-version"], capture_output=True, text=True, check=True, timeout=30)
    document = {**specification, "jar": str(executable), "classes": str(target.parent), "java": java.stderr.strip(),
                "bridge_sha256": files.digest(source), "class_sha256": files.digest(target)}
    files.write_json(manifest, document)
    files.write_json(study.directory / "engine.json", document)

    return Resource(directory, manifest)
