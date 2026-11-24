"""
Unit: original_benchmarks.exomiser.engine
Layer: Subsystem
Purpose: Acquire the exact original executable and complete reference databases.
Contract: Original CLI bootstrap uses hg19 support even for phenotype-only runs.
          No substitute gene universe, empty stores or newer databases are used.
"""

import shutil
import subprocess

from common import files

from .. import acquisition
from ..models import Resource


def initialize(settings, study):
    # Phase 1: Record the actual Java runtime before acquiring large inputs.
    java = shutil.which("java")

    if java is None:
        raise ValueError("Java is unavailable; use the original-benchmark Docker image")

    runtime = subprocess.run([java, "-version"], capture_output=True, text=True, check=True, timeout=30)
    catalogue = files.read_json(settings.catalogue)
    directory = settings.directories.system / "engine"
    downloads = settings.directories.system / "downloads"
    study.reporter.update("initialization", stage="original Exomiser 14.0.2")
    archive = acquisition.obtain(catalogue["software"], downloads / "software.zip")
    program = directory / "program"
    receipt = acquisition.unpack(archive, program, catalogue["software"], study.reporter)
    jar = program / catalogue["software"]["jar"]

    if not jar.is_file():
        raise ValueError("Original executable is absent from the pinned distribution")

    # Phase 2: Prepare complete native archives, checking CRC and published member hashes once.
    database_receipts = []

    for specification in catalogue["databases"]:
        study.reporter.update("initialization", stage="original database: " + specification["name"])
        archive = acquisition.obtain(specification, downloads / specification["name"], study.reporter)
        extracted = directory / "databases" / specification["name"].removesuffix(".zip")
        database_receipts.append(acquisition.unpack(archive, extracted, specification, study.reporter))

    # Phase 3: Publish explicit engine and native-data handles.
    manifest = directory / "manifest.json"
    document = {"java": java, "java_version": runtime.stderr.strip() or runtime.stdout.strip(), "jar": str(jar),
                "version": "14.0.2", "phenotype_version": "2406", "hg19_version": "2406",
                "phenotype_directory": str(directory / "databases/2406_phenotype/2406_phenotype"),
                "data_directory": str(directory / "databases/2406_hg19"),
                "program_extraction": receipt, "database_extractions": database_receipts,
                "inactive_hg38_service_not_loaded": True}
    files.write_json(manifest, document)
    files.write_json(study.directory / "engine.json", document)

    return Resource(directory, manifest)
