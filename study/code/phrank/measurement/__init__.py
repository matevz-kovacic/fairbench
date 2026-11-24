"""Measure the shared dated cohort with one native Phrank model per snapshot."""

from pathlib import Path

from common import files
from measurements import Measurement, planning, ranking, storage
from patients import catalogue

from .. import acquisition, dataset_inspection, dataset_processing
from ..dataset_normalization.annotations import ENTREZ
from . import native


def run(resources, settings, directory, *, snapshot_ids=None, patient_ids=None, reporter=None):
    shared, datasets, engine = resources["common"], resources["datasets"], resources["engine"]
    cases = catalogue.read(shared.patients)
    _selection(snapshot_ids, {row["id"] for row in datasets.intervals}, "snapshot")
    _selection(patient_ids, {row["patient_id"] for row in cases}, "patient")

    for case in cases:
        if not case["exclusion"] and not ENTREZ.fullmatch((case.get("truth") or {}).get("entrez_id") or ""):
            case["exclusion"] = "phrank_truth_entrez_id_missing"

    plan = planning.build(cases, datasets.intervals, settings["study_date"])
    provenance = {"system": "phrank", "study_date": settings["study_date"].isoformat(),
                  "engine": files.read_json(engine.manifest), "datasets": files.read_json(datasets.manifest),
                  "patients": files.identity(shared.patients.manifest), "analysis": settings["analysis"],
                  "python_hash_seed": 0, "implementation": implementation()}
    results = storage.initialize(directory, plan, provenance, snapshot_ids=snapshot_ids, patient_ids=patient_ids)
    by_id = {row["patient_id"]: row for row in cases}
    failure = None

    try:
        for interval in datasets.intervals:
            jobs = storage.pending(results, interval["id"])

            if not jobs:
                continue

            def consume(snapshot):
                inspection = {"status": "not_run", "reason": "software_validation_only"}
                reference = None
                _progress(reporter, interval["id"], stage="native model initialization")

                with native.session(engine, snapshot) as model:
                    if settings["analysis"]["deep_inspection"]:
                        _progress(reporter, interval["id"], stage="deep inspection")
                        inspection, reference = dataset_inspection.inspect(snapshot, model)

                    storage.dataset_status(results, interval["id"], {"normalization": "passed", "inspection": inspection,
                                                                    "provenance": snapshot.provenance})

                    for index, job in enumerate(jobs):
                        _progress(reporter, interval["id"], job["patient_id"], index, len(jobs))
                        _measure(job, by_id[job["patient_id"]], snapshot, model, reference, results)
                        _progress(reporter, interval["id"], job["patient_id"], index + 1, len(jobs))

                return inspection

            try:
                status = dataset_processing.process(interval, datasets, consume, reporter)

            except BaseException as error:
                try:
                    storage.dataset_status(results, interval["id"], {"status": "failed", "error_type": type(error).__name__,
                                                                    "error": str(error)})

                except Exception as diagnostic_error:
                    error.add_note("Could not record Phrank snapshot failure: " + str(diagnostic_error))

                raise

            storage.dataset_status(results, interval["id"], status)
            remaining = [item for item in datasets.intervals if storage.pending(results, item["id"])]
            required = [resource for item in remaining for resource in item["resources"].values()]
            acquisition.release_unused(datasets.directory / "downloads", required)

    except BaseException as error:
        failure = error
        raise

    finally:
        try:
            storage.finish(results)

        except Exception as error:
            if failure is None:
                raise

            failure.add_note("Could not export Phrank results: " + str(error))

    return results


def _measure(job, patient, snapshot, model, reference, results):
    try:
        candidates, diagnostics = native.run(patient, snapshot, model)

    except Exception as error:
        record = Measurement(**job, correct_gene_rank=None, candidate_count=None, outcome="failed")
        diagnostics = {"error_type": type(error).__name__, "error": str(error)}

    else:
        truth = patient["truth"]
        record = Measurement(**job, **ranking.evaluate(candidates, truth))
        matches = [row for row in candidates if ranking.matches_truth(row, truth)]
        expected = matches[0] if matches else None
        ordered = sorted((row["score"] for row in candidates), reverse=True)

        if expected and ordered.index(expected["score"]) + 1 != record.correct_gene_rank:
            raise ValueError("Independent gene-rank verification failed")

        if reference is not None:
            query, _ = native.phenotypes(patient, snapshot)
            diagnostics["score_validation"] = dataset_inspection.scores(query, candidates, reference)

        diagnostics.update(expected_gene=truth, expected_candidate=expected, rank_verified=True,
                           expected_gene_source_symbols=snapshot.genes.get(truth["entrez_id"], []),
                           higher_score_count=sum(row["score"] > expected["score"] for row in candidates) if expected else None,
                           tied_score_count=sum(row["score"] == expected["score"] for row in candidates) if expected else None)

    storage.save(results, record, diagnostics)


def implementation():
    from common.fingerprints import inventory
    return inventory(Path(__file__).parents[2], ("patients", "measurements", "phrank"))


def _selection(selected, known, name):
    if selected is not None and (not selected or set(selected) - known):
        raise ValueError("Invalid or empty " + name + " selection")


def _progress(reporter, snapshot, patient=None, completed=None, total=None, stage="patients"):
    if reporter is not None:
        reporter.update("measurements", stage=stage, snapshot=snapshot, patient=patient, completed=completed, total=total)
