"""
Unit: original_benchmarks.phen2disease.dataset_intervals
Layer: Subsystem
Purpose: Catalogue complete recovered historical states and verify dating bounds.
Contract: Require ontology, disease profiles and gene mappings strictly before
          both publication bounds. Never fill a historical gap with reference data.
"""

import hashlib
import json

from common import files
from original_benchmarks import temporal

from . import acquisition, patients as patient_sources
from .dataset_normalization import ontology
from .models import Resource


KINDS = ("ontology", "profiles", "genes")


def initialize(settings, patients, engine, study):
    directory = settings.directories.system / "datasets"
    catalogue = files.read_json(settings.catalogue)["history"]
    cases = patient_sources.select(files.read_json(patients.manifest)["cases"], settings)
    pending = True

    while pending:
        chosen = {}

        for case in cases:
            if case["date_exclusion"] or temporal.publication_issue(case["publication"]):
                continue

            for cutoff in (case["publication"]["lower"], case["publication"]["upper"]):
                state = select(catalogue, cutoff)

                if state:
                    item = state["components"]["ontology"]
                    chosen[item["url"], item.get("member")] = item

        pending = [item for item in chosen.values() if not item.get("header_verified")]

        for index, item in enumerate(pending, 1):
            study.reporter.update("initialization", stage="historical ontology dates", completed=index, total=len(pending))
            raw = acquisition.historical_inputs({"ontology": item}, directory / "downloads")["ontology"]
            item["archive_date_bound"] = item["date"]
            item["header_dates"] = ontology.dates(raw)
            item["date"] = max([item["date"], *item["header_dates"]])
            item["header_verified"] = True

    manifest = directory / "manifest.json"
    document = {"components": catalogue, "policy": "Latest recovered complete components strictly before the patient's source-publication bounds"}
    files.write_json(manifest, document)
    files.write_json(study.directory / "datasets.json", document)

    return Resource(directory, manifest)


def select(catalogue, cutoff):
    components = {}

    for kind in KINDS:
        eligible = [row for row in catalogue if row["kind"] == kind and row.get("accessible", True) and row["date"] < cutoff]

        if not eligible:
            return None

        components[kind] = max(eligible, key=lambda row: (row["date"], row["path"], row.get("member", "")))

    identity = {kind: {key: row.get(key) for key in ("url", "member", "git_blob_sha1", "date")} for kind, row in components.items()}
    checksum = hashlib.sha256(json.dumps(identity, sort_keys=True).encode()).hexdigest()

    return {"id": "history_" + checksum[:16], "components": components, "available_before": max(row["date"] for row in components.values())}
