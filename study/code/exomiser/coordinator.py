"""
Unit: exomiser.coordinator
Layer: Orchestrator
Purpose: Initialize independent study resources and coordinate dataset processing.
Contract: Pass explicit dates, directories and configuration to each subsystem.
          Return their handles so later measurement stages can receive exactly
          the resources they need. Each subsystem owns its internal files.
          This unit performs no I/O, validation, serialization or clock access.
          Measurements return a persistent result handle.
"""

from common import data as common_data, local_sources
from .adapters import configuration
from pathlib import Path
from common.progress import Reporter

from . import dataset_intervals, exomiser_engine, finalization, measurement, run_state


def run(*, profile=None, data_root=None, snapshot_ids=None, patient_ids=None, results_directory=None):
    # Phase 1: Read the fixed date and choose Exomiser's shared-data subdirectory.
    settings = configuration.read_settings(profile)

    if data_root is not None:
        settings["data_root"] = Path(data_root).resolve()
    study_date = settings["study_date"]
    data_directory = settings["data_root"] / "exomiser"

    directory = results_directory or data_directory / study_date.isoformat() / "measurements"
    directory = run_state.prepare(settings, directory, snapshot_ids, patient_ids)

    with Reporter(directory) as reporter:
        results = run_state.completed_measurements(directory)

        if results is None:
            # Phase 2: Initialize every required resource before measurement.
            resources = initialize(settings, reporter)
            finalization.prepare(resources, directory, settings["data_root"])

            # Phase 3: Measure eligible patients against each normalized dataset.
            reporter.update("measurements", stage="planning")
            results = measurement.run(resources, study_date, directory, snapshot_ids=snapshot_ids,
                                      patient_ids=patient_ids, reporter=reporter)

        # Phase 4: Keep shared inputs and results; release Exomiser-specific data.
        finalization.run(results, settings["data_root"], reporter)
        run_state.complete(directory)
        reporter.update("complete")

    return {"results": results}


def initialize(settings, reporter=None):
    study_date = settings["study_date"]
    data_directory = settings["data_root"] / "exomiser"

    # Phase 1: Require completed common preparation before system acquisition.
    shared = common_data.load(study_date, settings["data_root"], settings["common"], reporter=reporter)
    cached = (local_sources.read_catalogue(settings["cache_manifest"], settings["data_root"] / "raw")
              if settings["cache_manifest"] is not None else {})

    # Phase 2: Prepare dataset intervals.
    _progress(reporter, "dataset intervals")
    datasets = dataset_intervals.initialize(study_date, data_directory)

    # Phase 3: Select the engine and prepare its source.
    _progress(reporter, "engine")
    engine = exomiser_engine.initialize(study_date, data_directory, cached)

    return {"datasets": datasets, "engine": engine, "common": shared}


def _progress(reporter, stage):
    if reporter is not None:
        reporter.update("initialization", stage=stage)
