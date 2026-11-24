"""
Unit: original_benchmarks.phen2gene.measurement
Layer: Subsystem
Purpose: Measure author replay, rebuilt reference and prepublication arms.
Contract: Identical patients, scorer and candidate backgrounds across arms.
          Persist results before releasing each snapshot; no implicit resume.
"""

import csv
import hashlib
import io
import json
from collections import defaultdict

from common import files
from original_benchmarks import checkpoints, temporal

from .. import dataset_normalization, reference
from ..dataset_normalization import generator
from ..models import Resource
from . import scoring, summary


def run(resources, settings, study, *, baseline=None):
    plan = files.read_json(resources.plan.manifest)
    inputs = files.read_json(resources.patients.manifest)
    engine = files.read_json(resources.engine.manifest)
    backgrounds = [set(values) for values in inputs["backgrounds"]]
    scorer = scoring.Scorer(engine["artifacts"]["scorer.zip"]["path"])
    records = {}
    destination = study.directory / "measurements.jsonl"

    if baseline is None:
        with reference.opened(resources.reference) as (knowledge, outputs):
            for index, job in enumerate(plan["jobs"], 1):
                patient = job["patient"]
                study.reporter.update("measurements", stage="author replay", patient=patient["patient_id"],
                                      completed=index, total=len(plan["jobs"]))
                scores, weights, log = scorer.released(patient, knowledge)
                record = {"patient_id": patient["patient_id"], "group": patient["group"], "gene_symbol": patient["gene_symbol"],
                          "publication_cutoff": job["cutoff"], "source_publication": patient["source_publication"],
                          "publication": job["publication"], "date_basis": job["date_basis"], "date_review": patient.get("date_review"),
                          "stratum": job["stratum"], "exclusion": job["exclusion"], "software_test_only": settings.dry_run,
                          "reference_check": scoring.verify_released(scores, patient, outputs),
                          "arms": {"released_reference": {**scoring.ranks(scores, patient["gene_symbol"], backgrounds),
                                                           "weights": weights, "warnings": log}}}
                records[patient["patient_id"]] = record
                record["exclusion"] = scoring.replay_exclusion(job["exclusion"], record["reference_check"])
                _persist(destination, records)

            eligible = [job for job in plan["jobs"] if records[job["patient"]["patient_id"]]["exclusion"] is None]

            if eligible:
                _measure_state(None, eligible, resources, settings, study, scorer, backgrounds, records, destination, knowledge)

        checkpoints.capture("phen2gene", resources, settings, study, records)

    else:
        records = checkpoints.reuse(baseline, study)
        _persist(destination, records)

    grouped = defaultdict(list)
    eligible = [job for job in plan["jobs"] if records[job["patient"]["patient_id"]]["exclusion"] is None]

    for job in eligible if settings.mode != "reference" else []:
        grouped[job["state"]["id"]].append(job)

    for jobs in grouped.values():
        _measure_state(jobs[0]["state"], jobs, resources, settings, study, scorer, backgrounds, records, destination, None)

    result = summary.create(list(records.values()), inputs, plan)
    result["mode"] = settings.mode
    manifest = study.directory / "summary.json"
    files.write_json(manifest, result)

    return Resource(study.directory, manifest)


def _measure_state(state, jobs, resources, settings, study, scorer, backgrounds, records, destination, released):
    if state:
        temporal.require_prepublication(state, jobs)

    arm = "historical" if state else "rebuilt_reference"
    label = state["id"] if state else arm
    terms = sorted({term for job in jobs for term in job["patient"]["terms"]})
    generated, checks = {}, []

    with dataset_normalization.prepared(resources.engine, resources.datasets, state, study.reporter) as (work, provenance):
        for index, term in enumerate(terms, 1):
            study.reporter.update("measurements", stage="native term generation: " + term,
                                  snapshot=label, completed=index, total=len(terms))
            values = generator.generate(work, term)
            generated[term] = values
            check = {"term": term, "weight": values["weight"], "candidate_count": values["candidate_count"],
                     "table_sha256": hashlib.sha256(values["table"].encode()).hexdigest(),
                     "native_log_sha256": values["log_sha256"]}

            if state is None:
                check["released_comparison"] = _compare_term(values, term, released)

            checks.append(check)

        files.write_json(study.directory / "states" / (label + ".json"), {"arm": arm, "provenance": provenance, "checks": checks})

        for index, job in enumerate(jobs, 1):
            patient = job["patient"]
            study.reporter.update("measurements", stage="patients", snapshot=label, patient=patient["patient_id"],
                                  completed=index, total=len(jobs))
            scores, weights = scorer.rebuilt(patient, generated)
            records[patient["patient_id"]]["arms"][arm] = {
                **scoring.ranks(scores, patient["gene_symbol"], backgrounds), "weights": weights, "state_id": label}

        _persist(destination, records)

    # Only compact evidence and patient results survive the state context.
    generated.clear()


def _compare_term(values, term, archive):
    prefix = term.replace(":", "_")

    try:
        text = archive.read("Knowledgebase/" + prefix + ".candidate_gene_list").decode()
        weight = float(archive.read("skewness/" + prefix).decode().split()[0])

    except KeyError:
        return {"released_term_present": False}

    expected = {row["ID"]: row for row in csv.DictReader(io.StringIO(text), delimiter="\t")}
    actual = {row["ID"]: row for row in csv.DictReader(io.StringIO(values["table"]), delimiter="\t")}
    shared = expected.keys() & actual.keys()

    return {"released_term_present": True, "same_candidate_identities": expected.keys() == actual.keys(),
            "same_raw_scores": expected.keys() == actual.keys() and all(float(expected[key]["Score"]) == float(actual[key]["Score"]) for key in shared),
            "maximum_raw_score_difference": max((abs(float(expected[key]["Score"]) - float(actual[key]["Score"])) for key in shared), default=None),
            "released_weight": weight, "rebuilt_weight": values["weight"]}


def _persist(path, records):
    with files.atomic_file(path) as temporary:
        with temporary.open("w", encoding="utf-8", newline="\n") as stream:
            for record in records.values():
                stream.write(json.dumps(record, sort_keys=True) + "\n")
