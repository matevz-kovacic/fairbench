"""
Unit: original_benchmarks.exomiser.coordinator
Layer: Orchestrator
Purpose: Reproduce the public PhEval Exomiser arm and audit historical coverage.
Contract: Sequence independent resource owners without parsing or scoring here.
          Historical execution is not certified by a successful reference replay.
"""

from . import configuration
from .models import Resources


def run(subsystems, *, profile=None, data_root=None, results_directory=None, patient_ids=None, deep_inspection=False,
        dry_run=False, report_only=False, fairbench_only=False, reproduction_only=False, resume=False):
    # Phase 1: Resolve this original benchmark's independent configuration.
    settings = configuration.read_settings(profile, data_root=data_root, results_directory=results_directory,
                                           patient_ids=patient_ids, deep_inspection=deep_inspection, dry_run=dry_run)

    if sum((report_only, fairbench_only, reproduction_only)) > 1:
        raise ValueError("Choose only one execution mode")

    if resume and not fairbench_only:
        raise ValueError("--resume requires --fairbench-only")

    # A completed reproduction is immutable input to an independent temporal run.
    if fairbench_only:
        if resume:
            return {"results": subsystems.fairbench.run(settings, resume=True)}

        return {"results": subsystems.fairbench.run(settings)}

    # Report-only mode reuses completed measurements and bypasses initialization.
    if report_only:
        if patient_ids or deep_inspection or dry_run:
            raise ValueError("Report-only mode cannot change the saved study selection or validation mode")

        return {"results": subsystems.reporting.regenerate(settings.directories.results)}

    # Phase 2: Lock the study and preserve the implementation used for this run.
    with subsystems.execution.open(settings) as study:
        # Phase 3: Acquire original inputs, executable, published outputs and date evidence.
        resources = initialize(settings, subsystems, study)

        # Phase 4: Replay original cases and compare every scored gene with the deposit.
        results = subsystems.measurement.run(resources, settings, study)

        # Phase 5: Publish accuracy, reproduction checks and historical-coverage tables.
        subsystems.reporting.run(resources, results, settings, study)

        # Phase 6: Release this study's acquired data after durable reporting.
        subsystems.finalization.run(resources, results, settings, study)

        # Phase 7: Certify audit completion with its explicit reproduction outcome.
        subsystems.execution.complete(study, results)

    # Phase 8: Reuse the completed reproduction for the patient-specific temporal comparison.
    if not reproduction_only:
        results = subsystems.fairbench.run(settings)

    return {"results": results}


def initialize(settings, subsystems, study):
    # Phase 1: Acquire the authors' original phenotype-only cohort and source dates.
    patients = subsystems.patients.initialize(settings, study)

    # Phase 2: Prepare the original Exomiser 14.0.2 CLI and complete 2406 databases.
    engine = subsystems.engine.initialize(settings, study)

    # Phase 3: Recover the deposited rankings and reproduce the published counts.
    reference = subsystems.reference.initialize(settings, patients, engine, study)

    # Phase 4: Check public historical archive availability independently of compatibility.
    datasets = subsystems.dataset_intervals.initialize(settings, patients, engine, study)

    # Phase 5: Freeze replay selection and provisional source-date coverage decisions.
    plan = subsystems.planning.initialize(settings, patients, engine, reference, datasets, study)

    # Phase 6: Pass explicit handles to measurement and resource finalization.
    return Resources(patients=patients, engine=engine, reference=reference, datasets=datasets, plan=plan)
