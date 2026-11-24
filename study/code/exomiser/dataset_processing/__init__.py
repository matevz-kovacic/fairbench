"""
Unit: exomiser.dataset_processing
Layer: Orchestrator
Purpose: Process the prepared dataset intervals sequentially.
Contract: Trust intervals and engine configuration supplied by initialization.
          Do not reload manifests, infer sources, validate the plan, reorder or
          deduplicate intervals. Acquire and normalize each one. Deep inspection
          is an explicit software-validation option, disabled for study runs.
          Save evidence outside working data. Always clean disposable files,
          including on failure or interruption, then propagate the original error.
"""

from pathlib import Path

from .. import dataset_inspection, dataset_normalization
from . import acquisition, storage


def process(intervals, engine, data_directory, *, consume=None, retain_reports=True, reporter=None,
            download_directory=None, retain_downloads=False, deep_inspection=False):
    # Phase 1: Process each prepared interval in the supplied order.
    downloads = Path(download_directory) if download_directory is not None else Path(data_directory) / "downloads"

    for interval in intervals:
        _process_interval(interval, engine, data_directory, consume=consume, retain_reports=retain_reports,
                          reporter=reporter, download_directory=downloads, deep_inspection=deep_inspection)

    if not retain_downloads:
        acquisition.release_unused(downloads, [])


def _process_interval(interval, engine, data_directory, *, consume=None, retain_reports=True, reporter=None,
                      download_directory=None, deep_inspection=False):
    # Phase 1: Allocate a workspace owned by this processing attempt.
    workspace = storage.prepare_workspace(data_directory, interval)

    if download_directory is not None:
        workspace["downloads"] = Path(download_directory)

    # Phase 2: Process the dataset and preserve the evidence before cleanup.
    failure = None

    try:
        report = _prepare(interval, engine, workspace, consume=consume, reporter=reporter, deep_inspection=deep_inspection)
        storage.save_report(workspace, interval, engine, report, deep_inspection=deep_inspection)

    except BaseException as error:
        failure = error
        storage.record_failure(workspace, error)
        raise

    finally:
        # Phase 3: Release owned working data on every exit; retain diagnostics.
        storage.cleanup(workspace, failure)

        if not retain_reports:
            storage.discard_reports(workspace, failure)


def _prepare(interval, engine, workspace, *, consume=None, reporter=None, deep_inspection=False):
    # Phase 1: Acquire the resources named by this interval.
    storage.record_phase(workspace, "acquisition", reporter)
    options = {"reporter": reporter} if reporter is not None else {}
    original = acquisition.acquire(interval, engine, workspace, **options)

    # Phase 2: Normalize the acquired artifacts for the selected engine.
    storage.record_phase(workspace, "normalization", reporter)
    normalized = dataset_normalization.normalize(original, engine, workspace)
    storage.save_normalization(workspace, normalized)

    # Phase 3: Run exhaustive software validation only when explicitly requested.
    report = {"status": "not_run", "reason": "software_validation_only"}

    if deep_inspection:
        storage.record_phase(workspace, "deep_inspection", reporter)
        report = dataset_inspection.inspect(original, normalized, engine, workspace)

    # Phase 4: Consume the normalized snapshot before releasing its workspace.

    if consume is not None:
        storage.record_phase(workspace, "measurement", reporter)
        consume(normalized, report, workspace)

    return report


def release_unused(download_directory, intervals):
    acquisition.release_unused(download_directory, intervals)
