"""Acquire, normalize, optionally inspect, consume, and always release one state."""

import tempfile
from pathlib import Path

from common import parallel_acquisition

from .. import acquisition, dataset_normalization, operations


def process(interval, datasets, consume, reporter=None):
    def progress(stage):
        if reporter is not None:
            reporter.update("measurements", stage=stage, snapshot=interval["id"])

    progress("snapshot acquisition")
    acquired = parallel_acquisition.mapping(
        lambda resource: acquisition.obtain(resource, datasets.directory / "downloads"), interval["resources"])

    with operations.workspace(Path(tempfile.gettempdir()), "fairbench-phen2disease-snapshot-") as work:
        progress("normalization")
        snapshot = dataset_normalization.normalize(interval, acquired, work)
        failure = None

        try:
            inspection = consume(snapshot)

        except BaseException as error:
            failure = error
            raise

        finally:
            try:
                dataset_normalization.release(snapshot)

            except Exception as error:
                if failure is None:
                    raise

                failure.add_note("Could not release normalized Phen2Disease files: " + str(error))

    return {"normalization": "passed", "inspection": inspection, "provenance": snapshot.provenance,
            "temporary_data_removed": True}
