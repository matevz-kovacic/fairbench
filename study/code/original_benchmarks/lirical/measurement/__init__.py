"""
Unit: original_benchmarks.lirical.measurement
Layer: Subsystem
Purpose: Measure paired native disease retrieval with complete temporal states.
Contract: Frozen eligibility never depends on ranks. Missing diagnoses remain
          failures. Native and normalization owners release scratch on every exit.
"""

import json
from collections import Counter, defaultdict
from contextlib import closing

from common import files
from original_benchmarks import checkpoints, temporal
from original_benchmarks.metrics import validate_rank

from .. import dataset_inspection, dataset_normalization
from ..engine import native
from ..models import Resource
from .ranking import rank


def run(resources, settings, study, *, baseline=None):
    # Phase 1: Load the fixed software and the plan frozen before scoring.
    plan = files.read_json(resources.plan.manifest)
    engine = files.read_json(resources.engine.manifest)
    records = {job["patient"]["patient_id"]: _record(job, settings.dry_run) for job in plan["jobs"]}

    # Phase 2: Measure the recovered reference on every selected original entry.
    if baseline is None:
        _state(None, plan["jobs"], resources, engine, settings, study, records)
        checkpoints.capture("lirical", resources, settings, study, records)

    else:
        records = checkpoints.reuse(baseline, study)
        _persist(study.directory / "measurements.jsonl", records)

    # Phase 3: Measure eligible pairs grouped by their complete historical state.
    groups = defaultdict(list)

    for job in plan["jobs"]:
        if not job["exclusion"] and settings.mode != "reference":
            groups[job["state"]["id"]].append(job)

    for jobs in groups.values():
        _state(jobs[0]["state"], jobs, resources, engine, settings, study, records)

    # Phase 4: Publish the completed manifest for reporting and finalization.
    manifest = study.directory / "summary.json"
    files.write_json(manifest, {"status": "software_validation" if settings.dry_run else "complete",
                               "mode": settings.mode, "original_entries": plan["original_input_count"], "selected_entries": len(records),
                               "paired_entries": sum("historical" in row["arms"] for row in records.values()),
                               "exclusions": dict(Counter(row["exclusion"] for row in records.values() if row["exclusion"])),
                               "historical_states": len(groups), "exact_paper_replay": False,
                               "endpoint": "phenotype_only_disease_rank",
                               "reference_date": files.read_json(resources.reference.manifest)["date"]})

    return Resource(study.directory, manifest)


def _state(state, jobs, resources, engine, settings, study, records):
    if state:
        temporal.require_prepublication(state, jobs)

    arm = "historical" if state else "rebuilt_reference"
    label = state["id"] if state else arm

    with dataset_normalization.prepared(resources.reference, resources.datasets, state, study.reporter) as snapshot:
        queries = [_query(job["patient"], snapshot.graph) for job in jobs]
        expected = {row["patient_id"]: row for row in queries}
        checks, seen = {}, set()
        study.reporter.update("measurements", stage="native ontology and disease preparation", snapshot=label)

        with closing(native.evaluate(engine, snapshot, queries, study.reporter, label, inspect=settings.deep_inspection)) as outcomes:
            for outcome, audit in outcomes:
                identifier = outcome["patient_id"]

                if identifier not in expected or identifier in seen:
                    raise ValueError("Unexpected or repeated native patient outcome")

                query = expected[identifier]
                seen.add(identifier)
                target = records[identifier]["disease_id"]
                result = outcome["disease"]
                validate_rank(result)

                if result["candidate_count"] != audit["disease_count"]:
                    raise ValueError("Native candidate set differs from the loaded disease profiles")

                _validate_native_rank(result)

                if settings.deep_inspection:
                    expected_rank = rank(outcome["scores"], target)
                    expected_rank["native_rank"] = outcome["native_ranks"].get(target)

                    if result != expected_rank:
                        raise ValueError("Compact native evidence differs from the complete candidate ranking")

                if Counter(outcome["observed"]) != Counter(query["terms"]) or Counter(outcome["excluded"]) != Counter(query["negative_terms"]):
                    raise ValueError("Native evaluator changed the supplied positive or negative query")

                records[identifier]["arms"][arm] = {"disease": result, "state_id": label, "query": query,
                    "empty_query": not query["terms"] and not query["negative_terms"], "native_candidate_count": audit["disease_count"]}

                if settings.deep_inspection and not checks:
                    study.reporter.update("measurements", stage="deep parser inspection", snapshot=label)
                    checks = dataset_inspection.inspect(snapshot, audit)

        if seen != set(expected):
            raise ValueError("Native evaluator omitted planned patients")

        files.write_json(study.directory / "states" / (label + ".json"), {"provenance": snapshot.provenance,
                         "native_checks_requested": settings.deep_inspection, "native_checks": checks})
        _persist(study.directory / "measurements.jsonl", records)


def _validate_native_rank(result):
    position = result.get("native_rank")

    if result["present"]:
        if type(position) is not int or not result["best"] <= position <= result["worst"]:
            raise ValueError("Native rank must be an integer within the posterior-score tie bounds")

    elif position is not None:
        raise ValueError("An absent target cannot have a native rank")


def _query(patient, graph):
    result = {"patient_id": patient["patient_id"], "target": patient.get("disease_id") or ""}

    for key in ("terms", "negative_terms"):
        result[key] = [mapped for term in patient[key] if (mapped := graph.resolve(term))]
        result["unavailable_" + key] = [term for term in patient[key] if not graph.resolve(term)]

    result["contradictory_terms"] = sorted(set(result["terms"]) & set(result["negative_terms"]))

    return result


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
