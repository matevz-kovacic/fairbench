"""
Unit: patients.batch
Layer: Orchestrator
Purpose: Complete all shared patient inputs before measurement starts.
Contract: Publish readiness last; record unsupported inputs without changing
          phenotype-only eligibility. Unexpected failures abort preparation.
"""

from collections import Counter

from common import files
from . import catalogue, inputs, preparation
from .models import PreparedInputs, UnsupportedPatient


def prepare(handle, reporter=None):
    manifest = handle.directory / "inputs.json"
    catalogue_sha256 = files.digest(handle.patients)

    if manifest.exists():
        saved = files.read_json(manifest)

        if saved["catalogue_sha256"] != catalogue_sha256:
            raise ValueError("Prepared inputs belong to a different patient catalogue")

        return load(manifest)

    # Phase 1: Prepare every case with one owner of the shared background cache.
    cases = catalogue.read(handle)
    entries = {}

    with preparation.input_session(handle) as runtime:
        for index, patient in enumerate(cases):
            _progress(reporter, patient["patient_id"], index, len(cases))
            entries[patient["patient_id"]] = _prepare(handle, patient, runtime)
            _progress(reporter, patient["patient_id"], index + 1, len(cases))

    # Phase 2: Publish the complete outcome index only after temporary work is gone.
    files.write_json(manifest, {"schema": 1, "catalogue_sha256": catalogue_sha256, "entries": entries,
                               "counts": dict(Counter(row["status"] for row in entries.values()))})

    return PreparedInputs(handle.directory, manifest, entries)


def _prepare(handle, patient, runtime):
    record = {"source_sha256": patient["source_sha256"]}

    try:
        prepared = inputs.prepare_input(handle, patient, runtime=runtime)

    except UnsupportedPatient as error:
        return {**record, "status": "unavailable", "reason": str(error)}

    return {**record, "status": "ready", "vcf_sha256": prepared.sha256,
            "bytes": prepared.vcf.stat().st_size}


def load(manifest):
    saved = files.read_json(manifest)

    if saved.get("schema") != 1 or not isinstance(saved.get("entries"), dict):
        raise ValueError("Invalid prepared patient input index")

    for row in saved["entries"].values():
        if row.get("status") not in ("ready", "unavailable"):
            raise ValueError("Patient preparation contains an unfinished outcome")

    return PreparedInputs(manifest.parent, manifest, saved["entries"])


def _progress(reporter, identifier, completed, total):
    if reporter is not None:
        reporter.update("initialization", stage="patient inputs", patient=identifier, completed=completed, total=total)
