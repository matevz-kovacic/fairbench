"""
Unit: original_benchmarks.lirical.coordinator
Layer: Orchestrator
Purpose: Reconstruct the original public LIRICAL phenotype-only cohort with dated knowledge.
Contract: Sequence resource owners; no parsing, scoring or filesystem internals.
          Main-experiment patients, programs and results are outside this study.
"""

from original_benchmarks import checkpoints

from . import configuration
from .models import Resource, Resources


def run(subsystems, *, profile=None, data_root=None, results_directory=None, patient_ids=None, deep_inspection=False, dry_run=False, report_only=False, reference_only=False, fairbench_only=False):
    # Phase 1: Resolve this independent study's configuration and storage paths.
    settings = configuration.read_settings(profile, data_root=data_root, results_directory=results_directory,
                                           patient_ids=patient_ids, deep_inspection=deep_inspection, dry_run=dry_run,
                                           reference_only=reference_only, fairbench_only=fairbench_only)

    # Report-only mode reuses completed measurements and bypasses initialization.
    if report_only:
        if patient_ids or deep_inspection or dry_run:
            raise ValueError("Report-only mode cannot change the saved study selection or validation mode")

        return {"results": subsystems.reporting.regenerate(settings.directories.results)}

    # Phase 2: Open the locked execution context and freeze implementation provenance.
    with subsystems.execution.open(settings) as study:
        # Phase 3: Acquire original cohorts, fixed software and complete dated inputs.
        baseline = checkpoints.read("lirical", settings) if settings.mode == "historical" else None
        resources = initialize(settings, subsystems, study, baseline)

        # Phase 4: Measure the reconstructed reference and patient-specific historical arms.
        results = subsystems.measurement.run(resources, settings, study, baseline=baseline)

        # Phase 5: Write manuscript tables, paired estimates and supporting evidence.
        subsystems.reporting.run(resources, results, settings, study)

        # Phase 6: Release this study's acquired inputs after durable reporting.
        subsystems.finalization.run(resources, results, settings, study)

        # Phase 7: Certify completion after reporting and cleanup have succeeded.
        subsystems.execution.complete(study, results)

    return {"results": results}


def initialize(settings, subsystems, study, baseline=None):
    if baseline is not None:
        # Restore frozen case inputs and eligibility; reacquire only the fixed engine.
        patients = checkpoints.restore(baseline, "patients", settings, study, Resource)
        engine = subsystems.engine.initialize(settings, study)
        checkpoints.verify_engine(baseline, engine)
        reference = checkpoints.restore(baseline, "reference", settings, study, Resource)
        datasets = checkpoints.restore(baseline, "datasets", settings, study, Resource)
        plan = checkpoints.restore(baseline, "plan", settings, study, Resource)

        return Resources(patients=patients, engine=engine, reference=reference, datasets=datasets, plan=plan)

    # Phase 1: Acquire the original 384 public phenopackets and their date evidence.
    patients = subsystems.patients.initialize(settings, study)

    # Phase 2: Acquire and prepare the pinned original executable and its invocation bridge.
    engine = subsystems.engine.initialize(settings, study)

    # Phase 3: Acquire a complete recovered reference ontology and annotation pair.
    reference = subsystems.reference.initialize(settings, patients, engine, study)

    # Phase 4: Catalogue historical states and check selected ontology date bounds.
    datasets = subsystems.dataset_intervals.initialize(settings, patients, engine, study)

    # Phase 5: Freeze eligibility and the complete paired plan before any scoring.
    plan = subsystems.planning.initialize(settings, patients, engine, reference, datasets, study)

    # Phase 6: Pass independent resource handles to measurements and finalization.
    return Resources(patients=patients, engine=engine, reference=reference, datasets=datasets, plan=plan)
