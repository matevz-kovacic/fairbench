"""Acquire, normalize, optionally validate, consume and release one snapshot."""

import tempfile
from pathlib import Path

from common import parallel_acquisition

from .. import acquisition, dataset_inspection, dataset_normalization, operations


def process(interval, datasets, engine, shared, analysis, consume, reporter=None, *, deep_inspection=False):
    def progress(stage):
        if reporter is not None:
            reporter.update("measurements", stage=stage, snapshot=interval["id"])

    progress("snapshot acquisition")
    resources = {**interval["hpo"]["resources"], "genome": interval["genome"]}
    acquired = parallel_acquisition.mapping(
        lambda resource: acquisition.obtain(resource, datasets.directory / "downloads"), resources)

    with operations.workspace(Path(tempfile.gettempdir()), "fairbench-lirical-snapshot-") as work:
        progress("normalization")
        snapshot = dataset_normalization.normalize(interval, acquired, engine, shared.references.gene_identifiers, work)
        inspection = {"status": "not_run", "reason": "software_validation_only"}

        if deep_inspection:
            progress("deep inspection")
            inspection = dataset_inspection.inspect(snapshot, acquired, engine, work, analysis["java_memory_gb"])

        consume(snapshot, inspection, work)

    return {"normalization": "passed", "inspection": inspection, "provenance": snapshot.provenance,
            "temporary_data_removed": True}
