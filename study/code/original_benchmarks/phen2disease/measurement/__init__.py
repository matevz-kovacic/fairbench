"""
Unit: original_benchmarks.phen2disease.measurement
Layer: Subsystem
Purpose: Run reconstructed reference and complete per-patient historical inputs.
Contract: Keep all eligible patients, including missing truth targets. Models own
          memory caches; normalization owns scratch files. Persist before release.
"""

import json
from collections import Counter, defaultdict

from common import files
from original_benchmarks import checkpoints, temporal

from .. import dataset_normalization
from ..models import Resource
from .model import Model
from .ranking import rank


def run(resources, settings, study, *, baseline=None):
    # Phase 1: Read the frozen plan and bind the fixed author scoring sources.
    plan = files.read_json(resources.plan.manifest)
    sources = files.read_json(resources.engine.manifest)["sources"]
    records = {job["patient"]["patient_id"]: _record(job, settings.dry_run) for job in plan["jobs"]}

    # Phase 2: Measure every selected original entry with the rebuilt released inputs.
    if baseline is None:
        _state(None, plan["jobs"], resources, sources, settings, study, records)
        checkpoints.capture("phen2disease", resources, settings, study, records)

    else:
        records = checkpoints.reuse(baseline, study)
        _persist(study.directory / "measurements.jsonl", records)

    # Phase 3: Measure all eligible cases in their complete prepublication states.
    groups = defaultdict(list)

    for job in plan["jobs"]:
        if not job["exclusion"] and settings.mode != "reference":
            groups[job["state"]["id"]].append(job)

    for jobs in groups.values():
        _state(jobs[0]["state"], jobs, resources, sources, settings, study, records)

    # Phase 4: Publish the measurement manifest for the independent reporting stage.
    manifest = study.directory / "summary.json"
    files.write_json(manifest, {"status": "software_validation" if settings.dry_run else "complete",
                               "mode": settings.mode, "original_entries": plan["original_input_count"], "selected_entries": len(records),
                               "paired_entries": sum("historical" in row["arms"] for row in records.values()),
                               "exclusions": dict(Counter(row["exclusion"] for row in records.values() if row["exclusion"])),
                               "historical_states": len(groups), "exact_paper_replay": False})

    return Resource(study.directory, manifest)


def _state(state, jobs, resources, sources, settings, study, records):
    if state:
        temporal.require_prepublication(state, jobs)

    arm = "historical" if state else "rebuilt_reference"
    label = state["id"] if state else arm
    checks = []

    with dataset_normalization.prepared(resources.reference, resources.datasets, state, study.reporter) as snapshot:
        study.reporter.update("measurements", stage="information content and similarity preparation", snapshot=label)
        model = Model(snapshot, sources)

        try:
            for index, job in enumerate(jobs, 1):
                patient = job["patient"]
                study.reporter.update("measurements", stage="patients", snapshot=label, patient=patient["patient_id"], completed=index, total=len(jobs))
                (genes, diseases), retained = model.score(patient["terms"])
                records[patient["patient_id"]]["arms"][arm] = {
                    "gene": rank(genes, patient["gene_id"]), "disease": rank(diseases, patient["disease_id"]),
                    "disease_target_provided": bool(patient["disease_id"]), "retained_terms": retained,
                    "discarded_query_terms": sorted(set(patient["terms"]) - set(retained)), "state_id": label,
                    "truth_association_present": patient["gene_id"] in snapshot.links.get(patient["disease_id"], []) if patient["disease_id"] else None}

                if settings.deep_inspection:
                    study.reporter.update("measurements", stage="native score validation", snapshot=label, patient=patient["patient_id"])
                    checks.append({"patient_id": patient["patient_id"], **model.verify(patient["terms"])})

            files.write_json(study.directory / "states" / (label + ".json"), {
                "provenance": snapshot.provenance, "native_checks": checks, "native_checks_requested": settings.deep_inspection,
                "disease_profiles": len(snapshot.profiles), "information_terms": len(model.information),
                "similarity": "Regenerated bounded rows of the author strict-ancestor Lin matrix; float64; no released matrix used"})
            _persist(study.directory / "measurements.jsonl", records)

        finally:
            model.close()


def _record(job, dry_run):
    case = job["patient"]

    return {key: case[key] for key in ("patient_id", "cohort", "gene_symbol", "gene_id", "disease_id", "pmid", "doi",
                                      "publication", "date_basis", "stratum", "stratum_basis")} | {
        "exclusion": job["exclusion"], "component_age_days": job["component_age_days"], "arms": {}, "software_test_only": dry_run}


def _persist(path, records):
    with files.atomic_file(path) as temporary:
        with temporary.open("w", encoding="utf-8", newline="\n") as stream:
            for row in records.values():
                stream.write(json.dumps(row, sort_keys=True) + "\n")
