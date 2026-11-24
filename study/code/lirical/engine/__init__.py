"""Acquire a fixed LIRICAL distribution and compile its independent data inspector."""

import os
from pathlib import Path

from common import files, verification
from .. import acquisition, archives, operations
from ..models import Engine


def initialize(study_date, directory, resources):
    directory = Path(directory) / study_date.isoformat() / "engine"
    release = resources["engine"]

    if release["available_at"] > study_date.isoformat():
        raise ValueError("Pinned LIRICAL release is later than the study date")

    archive = acquisition.obtain(release, directory / "downloads")
    installed = directory / "distribution"
    archives.extract(archive, installed)
    jar = installed / ("lirical-cli-" + release["version"]) / ("lirical-cli-" + release["version"] + ".jar")
    jars = [jar, *sorted((jar.parent / "lib").glob("*.jar"))]

    if not jar.is_file() or len(jars) < 2:
        raise ValueError("LIRICAL distribution is incomplete")

    dependencies = os.pathsep.join(str(path) for path in jars)
    source = Path(__file__).with_name("Inspect.java")
    phenotype_source = Path(__file__).with_name("PhenotypeAudit.java")
    classes = directory / "classes"
    classes.mkdir(parents=True, exist_ok=True)

    with operations.workspace(directory, "compile-") as work:
        operations.execute(["javac", "-cp", dependencies, "-d", work, source, phenotype_source], work / "compile.log", timeout=120)
        for compiled in work.glob("*.class"):
            files.copy_atomic(compiled, classes / compiled.name)
        version = operations.execute(["java", "-jar", jar, "--version"], work / "version.log", timeout=60).strip()
        java_version = operations.execute(["java", "-version"], work / "java.log", timeout=60).strip()
        compiler_version = operations.execute(["javac", "-version"], work / "javac.log", timeout=60).strip()

    if release["version"] not in version:
        raise ValueError("LIRICAL executable version differs from its pin")

    transcripts = {}

    for name, resource in resources["transcripts"].items():
        if resource["available_at"] > study_date.isoformat():
            raise ValueError("Transcript resource is later than the study date")

        transcripts[name] = acquisition.obtain(resource, directory / "downloads")

    manifest = directory / "manifest.json"
    record = {"version": release["version"], "distribution": verification.identity(archive),
              "libraries": [files.identity(path) for path in jars], "inspector_source": files.identity(source),
              "phenotype_auditor_source": files.identity(phenotype_source),
              "java": java_version, "javac": compiler_version,
              "transcripts": {name: files.identity(path) for name, path in transcripts.items()},
              "policy": "Fixed runtime, bundled background frequencies and transcript definitions across snapshots."}

    if manifest.exists() and files.read_json(manifest) != record:
        raise ValueError("Existing LIRICAL engine or runtime identity changed")

    files.write_json(manifest, record)

    return Engine(directory, manifest, jar, os.pathsep.join((str(classes), dependencies)), release["version"], transcripts)


def cleanup_plan(handle):
    return {"directories": [str(handle.directory)], "manifest": str(handle.manifest)}


def finalize(plan, data_root):
    for directory in plan["directories"]:
        files.remove_tree(directory, root=data_root)
