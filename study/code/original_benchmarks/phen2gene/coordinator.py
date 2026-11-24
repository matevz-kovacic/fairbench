"""
Unit: original_benchmarks.phen2gene.coordinator
Layer: Orchestrator
Purpose: Coordinate a paired reconstruction of the original Phen2Gene benchmark.
Contract: Sequence independent subsystem calls and pass explicit resource handles.
          Subsystems own acquisition, dating, normalization, scoring and cleanup.
          The execution context records failure; completion follows finalization.
"""

from original_benchmarks import checkpoints

from . import configuration
from .models import Resource, Resources


def run(subsystems, *, profile=None, data_root=None, results_directory=None, patient_ids=None, deep_inspection=False, dry_run=False, report_only=False, reference_only=False, fairbench_only=False):
    # Phase 1: Resolve the pinned study configuration and portable storage paths.
    settings = configuration.read_settings(profile, data_root=data_root, results_directory=results_directory,
                                           patient_ids=patient_ids, deep_inspection=deep_inspection, dry_run=dry_run,
                                           reference_only=reference_only, fairbench_only=fairbench_only)

    # Report-only mode reuses completed measurements and bypasses initialization.
    if report_only:
        if patient_ids or deep_inspection or dry_run:
            raise ValueError("Report-only mode cannot change the saved study selection or validation mode")

        return {"results": subsystems.reporting.regenerate(settings.directories.results)}

    # Phase 2: Open the run, its progress reporter and its result provenance record.
    with subsystems.execution.open(settings) as study:
        # Phase 3: Initialize the original patients, fixed engine and paired dataset plan.
        baseline = checkpoints.read("phen2gene", settings) if settings.mode == "historical" else None
        resources = initialize(settings, subsystems, study, baseline)

        # Phase 4: Measure the same eligible patients with reference and historical knowledge.
        results = subsystems.measurement.run(resources, settings, study, baseline=baseline)

        # Phase 5: Write manuscript text, tables and patient-level supporting evidence.
        subsystems.reporting.run(resources, results, settings, study)

        # Phase 6: Release all acquired study inputs while retaining results.
        subsystems.finalization.run(resources, results, settings, study)

        # Phase 7: Publish completion only after reporting and finalization succeed.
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

    # Phase 1: Acquire the original benchmark cohort and its publication-date evidence.
    patients = subsystems.patients.initialize(settings, study)

    # Phase 2: Acquire the pinned author scorer and knowledge-base generator.
    engine = subsystems.engine.initialize(settings, study)

    # Phase 3: Acquire the released reference knowledge, outputs and candidate sets.
    reference = subsystems.reference.initialize(settings, patients, engine, study)

    # Phase 4: Catalogue complete historical knowledge states before patient publication.
    datasets = subsystems.dataset_intervals.initialize(settings, patients, engine, study)

    # Phase 5: Freeze eligibility, exclusions and the paired per-patient measurement plan.
    plan = subsystems.planning.initialize(settings, patients, engine, reference, datasets, study)

    # Phase 6: Return independent resource handles for measurement and finalization.
    return Resources(patients=patients, engine=engine, reference=reference, datasets=datasets, plan=plan)
