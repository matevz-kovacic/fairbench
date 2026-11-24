"""Read explicit study settings without consulting the clock."""

from datetime import date
from pathlib import Path

import yaml

from common.data import configuration as shared_configuration


def read_settings(profile=None):
    path = Path(profile or Path(__file__).with_name("profile.yaml")).resolve()
    value = yaml.safe_load(path.read_text(encoding="utf-8"))
    study_date = date.fromisoformat(value["study"]["as_of"])
    analysis = value["analysis"]
    execution = value.get("execution", {"patient_workers": 1})

    if set(execution) != {"patient_workers"} or type(execution["patient_workers"]) is not int or execution["patient_workers"] < 1:
        raise ValueError("Execution requires a positive integer patient_workers")

    if analysis["transcripts"] not in ("REFSEQ", "REFSEQ_CURATED", "ENSEMBL"):
        raise ValueError("Unsupported transcript database")

    for name in ("parallelism", "timeout_seconds", "java_memory_gb"):
        if type(analysis[name]) is not int or analysis[name] < 1:
            raise ValueError("Analysis setting must be a positive integer: " + name)

    if analysis["validation_policy"] != "LENIENT" or analysis["global"] is not False:
        raise ValueError("This study uses LENIENT validation and native non-global candidate selection")

    return {"study_date": study_date, "data_root": _path(path, value["data"]["root"]),
            "common": shared_configuration.read(_path(path, value["common"])),
            "analysis": analysis, "execution": execution, "resources": _path(path, value["resources"])}


def _path(profile, value):
    if not isinstance(value, str) or not value or "\\" in value or ":" in value or Path(value).is_absolute():
        raise ValueError("Profile paths must be portable relative paths")

    return (profile.parent / value).resolve()
