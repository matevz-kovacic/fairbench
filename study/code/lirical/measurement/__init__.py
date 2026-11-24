"""Measure eligible patients against inspected LIRICAL snapshots, dataset first."""

from pathlib import Path

import patients
from common import files
from measurements import Measurement, planning, ranking, storage, variant_audit
from patients import catalogue, phenotypes
from patients.models import UnsupportedPatient

from .. import acquisition, dataset_processing
from . import cohort_policy, input_audit, native, parallel


def run(resources, settings, directory, *, snapshot_ids=None, patient_ids=None, reporter=None):
    shared, datasets, engine = resources["common"], resources["datasets"], resources["engine"]
    cases = cohort_policy.apply(catalogue.read(shared.patients))
    _selection(snapshot_ids, {row["id"] for row in datasets.intervals}, "snapshot")
    _selection(patient_ids, {row["patient_id"] for row in cases}, "patient")
    plan = planning.build(cases, datasets.intervals, settings["study_date"])
    execution = settings.get("execution", {"patient_workers": 1})
    provenance = {"system": "lirical", "study_date": settings["study_date"].isoformat(),
                  "engine": files.read_json(engine.manifest), "datasets": files.read_json(datasets.manifest),
                  "patients": files.identity(shared.patients.manifest), "analysis": settings["analysis"],
                  "implementation": implementation(), "execution": execution,
                  "phenotype_policy": phenotypes.POLICY}
    results = storage.initialize(directory, plan, provenance, snapshot_ids=snapshot_ids, patient_ids=patient_ids)
    by_id = {row["patient_id"]: row for row in cases}
    failure = None

    try:
        for interval in datasets.intervals:
            jobs = storage.pending(results, interval["id"])

            if not jobs:
                continue

            prepared = _inputs(shared.inputs, jobs, by_id, results, reporter)
            jobs = [job for job in jobs if job["patient_id"] in prepared]

            if not jobs:
                continue

            def consume(snapshot, inspection, work):
                audits = variant_audit.capture(prepared, snapshot.variants, snapshot.clinvar,
                    engine.classpath, results.directory/'variant-audits'/interval['id'], reader='lirical')
                for pid, audit in audits.items(): by_id[pid]['variant_resource_audit'] = audit
                expectations = input_audit.prepare(list(prepared.values()), snapshot, engine, settings["analysis"], work)
                storage.dataset_status(results, interval["id"], {"normalization": "passed", "inspection": inspection,
                                                                "provenance": snapshot.provenance})

                _patients(jobs, prepared, by_id, snapshot, engine, settings["analysis"], work,
                          results, reporter, execution["patient_workers"], expectations)

            try:
                status = dataset_processing.process(interval, datasets, engine, shared, settings["analysis"], consume,
                                                    reporter, deep_inspection=True)

            except BaseException as error:
                try:
                    storage.dataset_status(results, interval["id"], {"status": "failed", "error_type": type(error).__name__,
                                                                    "error": str(error)})

                except Exception as diagnostic_error:
                    error.add_note("Could not record snapshot failure: " + str(diagnostic_error))

                raise

            storage.dataset_status(results, interval["id"], status)
            remaining = [item for item in datasets.intervals if storage.pending(results, item["id"])]
            required = [resource for item in remaining for resource in [item["genome"], *item["hpo"]["resources"].values()]]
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

            failure.add_note("Could not export LIRICAL results: " + str(error))

    return results


def _inputs(handle, jobs, cases, results, reporter):
    prepared = {}

    for index, job in enumerate(jobs):
        _progress(reporter, job["dataset_id"], job["patient_id"], index, len(jobs), stage="patient inputs")

        try:
            prepared[job["patient_id"]] = patients.read_input(handle, cases[job["patient_id"]])

        except UnsupportedPatient as error:
            storage.exclude(results, job["patient_id"], str(error))

    return prepared


def _measure(job, patient, truth, snapshot, engine, analysis, work, results, expectation, audit=None):
    try:
        candidates, diagnostics = native.run(patient, snapshot, engine, analysis, work, phenotype_expectation=expectation)

    except Exception as error:
        _record(job, truth, results, None, error)

    else:
        diagnostics["variant_resource_audit"] = audit
        _record(job, truth, results, (candidates, diagnostics), None)


def _patients(jobs, prepared, cases, snapshot, engine, analysis, work, results, reporter, workers, expectations):
    if workers == 1:
        for index, job in enumerate(jobs):
            _progress(reporter, job["dataset_id"], job["patient_id"], index, len(jobs))
            _measure(job, prepared[job["patient_id"]], cases[job["patient_id"]]["truth"],
                     snapshot, engine, analysis, work, results, expectations[job["patient_id"]],
                     cases[job["patient_id"]].get("variant_resource_audit"))
            _progress(reporter, job["dataset_id"], job["patient_id"], index + 1, len(jobs))

        return

    completed = 0
    _progress(reporter, jobs[0]["dataset_id"], "", completed, len(jobs))

    def execute(job, cancel):
        return native.run(prepared[job["patient_id"]], snapshot, engine, analysis, work, cancel=cancel,
                          phenotype_expectation=expectations[job["patient_id"]])

    def consume(job, value, error):
        nonlocal completed
        if value is not None:
            value[1]["variant_resource_audit"] = cases[job["patient_id"]].get("variant_resource_audit")
        _record(job, cases[job["patient_id"]]["truth"], results, value, error)
        completed += 1
        _progress(reporter, job["dataset_id"], job["patient_id"], completed, len(jobs))

    parallel.run(jobs, execute, consume, workers)


def _record(job, truth, results, value, error):
    if error is not None:
        record = Measurement(**job, correct_gene_rank=None, candidate_count=None, outcome="failed")
        diagnostics = {"error_type": type(error).__name__, "error": str(error)}

    else:
        candidates, diagnostics = value
        record = Measurement(**job, **ranking.evaluate(candidates, truth))
        diagnostics["expected_gene"] = truth
        diagnostics['native_causal_gene_records'] = [raw for item in candidates
            if ranking.matches_truth(item, truth) for raw in item.get('audit_native_records', [])]
        matches = [row for row in candidates if ranking.matches_truth(row, truth)]

        if matches:
            ordered = sorted((row["score"] for row in candidates), reverse=True)

            if ordered.index(matches[0]["score"]) + 1 != record.correct_gene_rank:
                raise ValueError("Independent gene-rank verification failed")

        diagnostics["rank_verified"] = True

    storage.save(results, record, diagnostics)


def implementation():
    from common.fingerprints import inventory
    return inventory(Path(__file__).parents[2], ("patients", "measurements", "lirical"))


def _selection(selected, known, name):
    if selected is not None and (not selected or set(selected) - known):
        raise ValueError("Invalid or empty " + name + " selection")


def _progress(reporter, snapshot, patient, completed, total, stage="patients"):
    if reporter is not None:
        reporter.update("measurements", stage=stage, snapshot=snapshot, patient=patient, completed=completed, total=total)
