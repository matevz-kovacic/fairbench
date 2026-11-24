"""Dataset-first Exomiser measurements using shared patient and result handles."""

from pathlib import Path
import tempfile

import patients
from common import files
from measurements import Measurement, planning, ranking, storage, variant_audit
from ..adapters import java
from patients import catalogue, sex
from patients.models import UnsupportedPatient

from .. import dataset_processing
from . import batch, parallel


def run(resources, study_date, directory, *, snapshot_ids=None, patient_ids=None, reporter=None):
    prepared = resources["common"].patients
    cases = catalogue.read(prepared)
    intervals = resources["datasets"]["intervals"]
    _selection(snapshot_ids, {item["id"] for item in intervals}, "snapshot")
    _selection(patient_ids, {item["patient_id"] for item in cases}, "patient")
    plan = planning.build(cases, intervals, study_date)
    engine = resources["engine"]
    downloads = resources["datasets"]["directory"] / "downloads"
    analysis_path = engine["runtime"]["root"] / "examples" / "preset-exome-analysis.yml"
    provenance = _provenance(resources, study_date, analysis_path)
    results = storage.initialize(directory, plan, provenance, snapshot_ids=snapshot_ids, patient_ids=patient_ids)
    cases_by_id = {item["patient_id"]: item for item in cases}

    failure = None

    try:
        for interval in intervals:
            jobs = storage.pending(results, interval["id"])

            if not jobs:
                continue

            inputs = _inputs(resources["common"].inputs, jobs, cases_by_id, results, reporter)
            jobs = [job for job in jobs if job["patient_id"] in inputs]

            if not jobs:
                continue

            snapshot_status = {}

            def measure(normalized, inspection, workspace):
                stores = {a['role']: a['files'][0]['path'] for a in normalized['artifacts']
                          if a['role'] in ('variants','clinvar')}
                audits = variant_audit.capture(inputs, stores['variants'], stores['clinvar'],
                    java.classpath(engine, 'pinned'), results.directory/'variant-audits'/interval['id'])
                for pid, audit in audits.items(): cases_by_id[pid]['variant_resource_audit'] = audit
                snapshot_status.update(normalization="passed", deep_inspection=inspection["status"],
                                       preservation=inspection,
                                       acquisition=files.read_json(workspace["reports"] / "acquisition.json"),
                                       conversion=normalized)
                storage.dataset_status(results, interval["id"], snapshot_status)

                if parallel.WORKERS > 1:
                    _measure_parallel(jobs, inputs, cases_by_id, normalized, engine, analysis_path,
                                      workspace["work"] / "measurements", results, reporter)
                    return

                for start in range(0, len(jobs), batch.SIZE):
                    selected = jobs[start:start + batch.SIZE]
                    if reporter is not None:
                        reporter.update("measurements", stage="patients: native batch", snapshot=interval["id"],
                                        completed=start, total=len(jobs))
                    _measure_batch(selected, inputs, cases_by_id, normalized, engine, analysis_path,
                                   workspace["work"] / "measurements", results, reporter, start, len(jobs))

            try:
                options = {"reporter": reporter} if reporter is not None else {}
                # Select an integration input independently of outcomes. The
                # source-only package contains no saved patient VCF fixture.
                sample = inputs[min(inputs)]
                checked_engine = dict(engine, integration_sample={
                    'vcf_sha256': sample.sha256,
                    'sample': {'genomeAssembly': sample.assembly, 'vcf': str(sample.vcf),
                               'proband': 'PATIENT', 'sex': sex.exomiser(sample.sex),
                               'hpoIds': list(sample.hpo_ids)}})
                # Disposable conversions belong to the container layer, not the results volume.
                with tempfile.TemporaryDirectory(prefix="fairbench-exomiser-") as scratch:
                    dataset_processing.process([interval], checked_engine, Path(scratch), consume=measure,
                                               retain_reports=False, download_directory=downloads, retain_downloads=True,
                                               deep_inspection=True, **options)

            except BaseException as error:
                try:
                    storage.dataset_status(results, interval["id"], {"status": "failed", "error_type": type(error).__name__, "error": str(error)})

                except Exception as diagnostic_error:
                    error.add_note("Could not save dataset failure status: " + str(diagnostic_error))

                raise

            storage.dataset_status(results, interval["id"], {**snapshot_status, "temporary_data_removed": True})
            pending = [item for item in intervals if storage.pending(results, item["id"])]
            dataset_processing.release_unused(downloads, pending)

    except BaseException as error:
        failure = error
        raise

    finally:
        try:
            storage.finish(results)

        except Exception as error:
            if failure is None:
                raise

            failure.add_note("Could not publish the measurement summary: " + str(error))

    return results


def _inputs(prepared, jobs, cases, results, reporter):
    inputs = {}

    for index, job in enumerate(jobs):
        identifier = job["patient_id"]

        if reporter is not None:
            reporter.update("measurements", stage="patient inputs", snapshot=job["dataset_id"],
                            patient=identifier, completed=index, total=len(jobs))

        try:
            inputs[identifier] = patients.read_input(prepared, cases[identifier])

        except UnsupportedPatient as error:
            storage.exclude(results, identifier, str(error))

    return inputs


def _measure_batch(jobs, inputs, cases, normalized, engine, analysis_path, directory, results,
                   reporter, start, total):
    saved = set()

    def consume(index, candidates, diagnostics):
        if index != len(saved) or index >= len(jobs):
            raise ValueError("Native batch returned an unexpected case index")
        job = jobs[index]
        diagnostics['variant_resource_audit'] = cases[job['patient_id']].get('variant_resource_audit')
        _record(job, cases[job["patient_id"]]["truth"], candidates, diagnostics, results)
        saved.add(index)
        if reporter is not None:
            reporter.update("measurements", stage="patients", snapshot=job["dataset_id"],
                            patient=job["patient_id"], completed=start + index + 1, total=total)

    try:
        batch.run([inputs[job["patient_id"]] for job in jobs], normalized, engine, analysis_path, directory, consume)
    except batch.NativeBatchError as error:
        for index, job in enumerate(jobs):
            if index not in saved:
                record = Measurement(**job, correct_gene_rank=None, candidate_count=None, outcome="failed")
                storage.save(results, record, {"error_type": type(error).__name__, "error": str(error)})
        raise
    if len(saved) != len(jobs):
        raise ValueError("Native batch did not deliver every requested case")


def _measure_parallel(jobs, inputs, cases, normalized, engine, analysis_path, directory, results, reporter):
    groups = [jobs[start:start + batch.SIZE] for start in range(0, len(jobs), batch.SIZE)]
    completed = 0

    def progress(patient=None):
        if reporter is not None:
            reporter.update("measurements", stage="patients: concurrent native batches", snapshot=jobs[0]["dataset_id"],
                            patient=patient, completed=completed, total=len(jobs))

    def execute(group, cancel):
        held = []

        def capture(index, candidates, diagnostics):
            if index != len(held) or index >= len(group):
                raise ValueError("Native batch returned an unexpected case index")

            held.append((candidates, diagnostics))

        batch.run([inputs[job["patient_id"]] for job in group], normalized, engine, analysis_path,
                  directory, capture, cancel=cancel)

        if len(held) != len(group):
            raise ValueError("Native batch did not deliver every requested case")

        return held

    def consume(group, held, error):
        nonlocal completed

        if error is not None:
            if isinstance(error, batch.NativeBatchError):
                for job in group:
                    record = Measurement(**job, correct_gene_rank=None, candidate_count=None, outcome="failed")
                    storage.save(results, record, {"error_type": type(error).__name__, "error": str(error)})

            raise error

        for job, (candidates, diagnostics) in zip(group, held, strict=True):
            diagnostics['variant_resource_audit'] = cases[job['patient_id']].get('variant_resource_audit')
            _record(job, cases[job["patient_id"]]["truth"], candidates, diagnostics, results)
            completed += 1
            progress(job["patient_id"])

    progress()
    parallel.run(groups, execute, consume, parallel.WORKERS)


def _record(job, truth, candidates, diagnostics, results):
    record = Measurement(**job, **ranking.evaluate(candidates, truth))
    diagnostics["expected_gene"] = truth
    diagnostics["rank_verification"] = _verify_rank(candidates, truth, record.correct_gene_rank)
    diagnostics['native_causal_gene_records'] = [raw for item in candidates
        if ranking.matches_truth(item, truth) for raw in item.get('audit_native_records', [])]
    storage.save(results, record, diagnostics)


def _verify_rank(candidates, truth, rank):
    # Independent counting from an ordered score sequence checks the stored rank.
    matched = [item for item in candidates if ranking.matches_truth(item, truth)]

    if not matched:
        if rank is not None:
            raise ValueError("Stored rank claims a missing gene")

        return {"matched_genes": 0}

    score = matched[0]["score"]
    ordered = sorted((item["score"] for item in candidates), reverse=True)
    independently_ranked = ordered.index(score) + 1

    if independently_ranked != rank:
        raise ValueError("Independent rank verification failed")

    return {"matched_genes": len(matched), "higher_scoring_genes": independently_ranked - 1,
            "tied_genes": ordered.count(score), "correct_gene_score": score}


def _selection(selected, known, kind):
    if selected is not None and (not selected or set(selected) - known):
        raise ValueError("Invalid or empty " + kind + " selection")


def _provenance(resources, study_date, analysis_path):
    return {"system": "exomiser", "study_date": study_date.isoformat(),
            "patients": files.identity(resources["common"].patients.manifest),
            "dataset_intervals": resources["datasets"]["intervals"],
            "engine": files.identity(resources["engine"]["manifest"]),
            "runtime": resources["engine"]["runtime"]["identity"], "analysis": files.identity(analysis_path),
            "execution": {"mode": "native_batch", "maximum_cases_per_process": batch.SIZE,
                          "concurrent_batches": parallel.WORKERS},
            "implementation": implementation()}


def implementation():
    from common.fingerprints import inventory
    return inventory(Path(__file__).parents[2], ("patients", "measurements", "exomiser"))
