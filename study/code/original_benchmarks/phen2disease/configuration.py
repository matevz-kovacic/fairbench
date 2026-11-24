"""
Unit: original_benchmarks.phen2disease.configuration
Layer: Adapter
Purpose: Resolve the independent benchmark configuration and storage locations.
Contract: Relative profile paths work on the host and under /app in Docker.
          Creates no files. Directory creation belongs to the resource owners.
"""

import re
from dataclasses import replace

from original_benchmarks import checkpoints
from datetime import date
from pathlib import Path

import yaml

from .models import Directories, Settings


def read_settings(profile=None, *, data_root=None, results_directory=None, patient_ids=None, deep_inspection=False, dry_run=False, reference_only=False, fairbench_only=False):
    path = Path(profile or Path(__file__).with_name("profile.yaml")).resolve()
    value = yaml.safe_load(path.read_text(encoding="utf-8"))
    study_id = _study_id(value["study"]["id"])
    study_date = date.fromisoformat(str(value["study"]["as_of"]))
    directories = _directories(path, value, study_id, data_root, results_directory)
    catalogue = _relative(path, value["resources"])
    selected = _patients(patient_ids)
    mode = checkpoints.mode(reference_only, fairbench_only)

    if dry_run:
        directories = replace(directories, system=directories.system / "dry-run",
                              patients=directories.system / "dry-run" / "patients",
                              results=directories.results / "dry-run")

    if mode == "historical":
        directories = replace(directories, results=directories.results / "fairbench")

    return Settings(study_id, study_date, directories, catalogue, selected, deep_inspection, dry_run, mode)


def _study_id(value):
    if not isinstance(value, str) or re.fullmatch(r"[a-z0-9][a-z0-9_-]*", value) is None:
        raise ValueError({"code": "phen2disease_study_id", "message": "Study ID must be a portable directory name."})

    return value


def _relative(profile, value):
    if not isinstance(value, str) or not value or "\\" in value or ":" in value or Path(value).is_absolute():
        raise ValueError({"code": "phen2disease_profile_path", "message": "Profile paths must be portable relative paths."})

    return (profile.parent / value).resolve()


def _directories(profile, value, study_id, data_root, results_directory):
    data = Path(data_root).resolve() if data_root is not None else _relative(profile, value["data"]["root"])
    system = data / "phen2disease" / study_id
    patients = system / "patients"
    results = (Path(results_directory).resolve() if results_directory is not None
               else _relative(profile, value["results"]["root"]) / "phen2disease" / study_id)

    if results.is_relative_to(data) or data.is_relative_to(results):
        raise ValueError({"code": "phen2disease_results_path", "message": "Results and acquired data must have separate roots."})

    return Directories(data=data, patients=patients, system=system, results=results)


def _patients(values):
    if values is None:
        return None

    if not values or any(not isinstance(value, str) or not value for value in values):
        raise ValueError({"code": "phen2disease_patient_selection", "message": "An explicit patient selection must contain IDs."})

    return tuple(sorted(set(values)))
