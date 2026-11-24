"""
Unit: common.data.storage
Layer: Adapter
Purpose: Publish and load completed common preparation through explicit handles.
Contract: Readers do no acquisition, locking, repair or large-file rescanning.
          Configuration and preparation code identify immutable generations.
"""

import hashlib
import json
from dataclasses import asdict
from pathlib import Path

from common import files
from patients import batch, phenotypes
from patients.models import PatientCatalogue
from patients.references.models import PatientReferences
from patients.sources import storage as source_storage
from .models import CommonData


def request(study_date, settings):
    root = Path(__file__).resolve().parents[2]
    from common.fingerprints import inventory
    implementation = inventory(root, ("patients",))

    return {"schema": 2, "phenotype_policy": phenotypes.POLICY, "study_date": study_date.isoformat(),
            "configuration": _configuration(settings), "implementation": implementation}


def _configuration(value):
    # Evidence identity is independent of where frozen source code is located.
    if isinstance(value, dict):
        ignored = {"path"} if {"sha256", "bytes", "path"} <= value.keys() else set()

        return {key: _configuration(item) for key, item in value.items() if key not in ignored}

    if isinstance(value, (list, tuple)):
        return [_configuration(item) for item in value]

    return value


def location(directory, expected):
    signature = hashlib.sha256(json.dumps(expected, sort_keys=True).encode()).hexdigest()

    return Path(directory) / "patients" / expected["study_date"] / "preparation" / signature / "ready.json"


def publish(handle, expected):
    manifest = location(handle.directory, expected)
    references = _paths(asdict(handle.references))
    patients = _paths(asdict(handle.patients))
    identities = {name: files.identity(path) for name, path in (
        ("sources", handle.sources.manifest), ("references", handle.references.manifest),
        ("patients", handle.patients.manifest), ("inputs", handle.inputs.manifest))}
    files.write_json(manifest, {"status": "ready", "request": expected, "identities": identities,
                               "references": references, "patients": patients})

    return handle


def _paths(record):
    return {key: str(value) if isinstance(value, Path) else value for key, value in record.items()}


def load(directory, study_date, expected):
    directory = Path(directory).resolve()
    manifest = location(directory, expected)

    if not manifest.exists():
        raise ValueError("Common data is not prepared for this configuration and code. "
                         "Run the common preparation service before measurements.")

    record = files.read_json(manifest)

    if record.get("status") != "ready" or record.get("request") != expected:
        raise ValueError("Common preparation is incomplete or belongs to another configuration")

    # Only the small published manifests are checked here, never the genomes or VCFs.
    for identity in record["identities"].values():
        if files.identity(identity["path"]) != identity:
            raise ValueError("Published common preparation metadata changed: " + identity["path"])

    source_manifest = Path(record["identities"]["sources"]["path"])
    sources = source_storage.handle(source_manifest.parent, study_date, files.read_json(source_manifest))
    references = PatientReferences(**_restore(record["references"]))
    patients = PatientCatalogue(**_restore(record["patients"]))
    inputs = batch.load(Path(record["identities"]["inputs"]["path"]))

    return CommonData(directory, sources, references, patients, inputs)


def _restore(record):
    return {key: tuple(value) if key == "normalizer" else Path(value) for key, value in record.items()}
