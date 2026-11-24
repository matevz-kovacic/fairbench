"""Freeze the invocation and recognize completed measurements without their inputs."""

import json
from pathlib import Path

from common import files
from measurements import storage
from . import measurement


def prepare(settings, directory, snapshot_ids, patient_ids):
    directory = Path(directory).resolve()
    request = {"settings": json.loads(json.dumps(settings, default=str)),
               "snapshots": sorted(snapshot_ids) if snapshot_ids is not None else None,
               "patients": sorted(patient_ids) if patient_ids is not None else None,
               "implementation": measurement.implementation()}
    path = directory / "run.json"

    if path.exists():
        if files.read_json(path)["request"] != request:
            raise ValueError("Run directory belongs to a different invocation or implementation")

    else:
        if (directory / "manifest.json").exists():
            raise ValueError("Existing results have no lifecycle record; use a new run directory")

        files.write_json(path, {"schema": 1, "request": request, "complete": False})

    return directory


def completed_measurements(directory):
    results = storage.locate(directory)

    if not results.manifest.exists() or files.read_json(results.manifest).get("status") != "complete":
        return None

    storage.verify_complete(results)

    return results


def complete(directory):
    path = directory / "run.json"
    record = files.read_json(path)
    record["complete"] = True
    files.write_json(path, record)
