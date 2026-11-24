"""Initialize independent Phen2Disease resources, measure, then finalize their owners."""

import os
from pathlib import Path

from common import data as common_data, files
from common.progress import Reporter

from . import configuration, dataset_intervals, engine, finalization, measurement, run_state


def run(*, profile=None, data_root=None, snapshot_ids=None, patient_ids=None, results_directory=None, deep_inspection=False):
    # Phase 1: Read configuration and freeze the invocation in its results directory.
    if os.environ.get("PYTHONHASHSEED") != "0":
        raise ValueError("Use python -B run_phen2disease.py to initialize deterministic native scoring")

    settings = configuration.read_settings(profile)
    settings["analysis"]["deep_inspection"] = deep_inspection

    if data_root is not None:
        settings["data_root"] = Path(data_root).resolve()

    directory = results_directory or settings["data_root"].parent / "results" / "phen2disease" / settings["study_date"].isoformat()
    directory = run_state.prepare(settings, directory, snapshot_ids, patient_ids)

    with Reporter(directory) as reporter:
        # Phase 2: Resume completed measurements or initialize their independent resources.
        results = run_state.completed_measurements(directory)

        if results is None:
            resources = initialize(settings, reporter)
            finalization.prepare(resources, directory, settings["data_root"])

            # Phase 3: Measure eligible patients against each normalized dataset snapshot.
            reporter.update("measurements", stage="planning")
            results = measurement.run(resources, settings, directory, snapshot_ids=snapshot_ids,
                                      patient_ids=patient_ids, reporter=reporter)

        # Phase 4: Finalize Phen2Disease resource owners, retaining shared inputs and results.
        finalization.run(results, settings["data_root"], reporter)
        run_state.complete(directory)
        reporter.update("complete")

    return {"results": results}


def initialize(settings, reporter=None):
    # Phase 1: Require completed common preparation before system acquisition.
    study_date = settings["study_date"]
    directory = settings["data_root"] / "phen2disease"
    shared = common_data.load(study_date, settings["data_root"], settings["common"], reporter=reporter)

    # Phase 2: Load the resource catalogue and check its supported study horizon.
    resources = files.read_json(settings["resources"])

    if study_date.isoformat() > resources["verified_through"]:
        raise ValueError("Refresh the Phen2Disease resource catalogue for this later study date")

    # Phase 3: Prepare the dated dataset intervals used to schedule measurements.
    _progress(reporter, "dataset intervals")
    datasets = dataset_intervals.initialize(study_date, directory, resources)

    # Phase 4: Acquire the pinned engine and its unchanged author implementation.
    _progress(reporter, "engine")
    executable = engine.initialize(study_date, directory, resources)

    # Phase 5: Return explicit handles for measurement and owner-managed finalization.
    return {"datasets": datasets, "engine": executable, "common": shared}


def _progress(reporter, stage):
    if reporter is not None:
        reporter.update("initialization", stage=stage)
