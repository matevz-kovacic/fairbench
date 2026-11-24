"""
Unit: original_benchmarks.phen2gene.dataset_intervals
Layer: Subsystem
Purpose: Describe recoverable complete historical generator input states.
Contract: Select only dated artifacts strictly before the patient cutoff. Every
          consumed database is replaced; unavailable states never use future data.
"""

from datetime import date

from common import files

from .models import Resource


def initialize(settings, patients, engine, study):
    directory = settings.directories.system / "datasets"
    catalogue = files.read_json(settings.catalogue)["history"]
    states = []

    for bundle in catalogue["phenolyzer_bundles"]:
        for profile in catalogue["profiles"]:
            available = max(bundle["commit_date"], profile["date"])

            if available > settings.study_date.isoformat():
                continue

            states.append({"id": bundle["commit"][:12] + "_" + profile["date"],
                           "available_before": available, "bundle": bundle, "profiles": profile,
                           "date_basis": "Immutable upstream commit containing every database byte; dated archived HPO projection",
                           "limitation": "Latest recovered state, not necessarily latest knowledge then available."})

    manifest = directory / "manifest.json"
    files.write_json(manifest, {"states": states, "protocol": catalogue["date_policy"]})
    files.write_json(study.directory / "datasets.json", files.read_json(manifest))

    return Resource(directory, manifest)


def select(states, cutoff):
    date.fromisoformat(cutoff)
    eligible = [state for state in states if state["available_before"] < cutoff]

    return max(eligible, key=lambda state: (state["bundle"]["commit_date"], state["profiles"]["date"]), default=None)
