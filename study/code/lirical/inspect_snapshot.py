"""Explicit development command for exhaustive validation of one LIRICAL snapshot."""

import argparse
from pathlib import Path

from common import files
from . import configuration, coordinator, dataset_processing


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--snapshot", required=True)
    parser.add_argument("--profile")
    parser.add_argument("--report", required=True, type=Path)
    options = parser.parse_args()
    settings = configuration.read_settings(options.profile)
    resources = coordinator.initialize(settings)
    intervals = [item for item in resources["datasets"].intervals if item["id"] == options.snapshot]

    if len(intervals) != 1:
        parser.error("Expected exactly one initialized snapshot with this id")

    report = dataset_processing.process(intervals[0], resources["datasets"], resources["engine"],
                                        resources["common"], settings["analysis"], _consume, deep_inspection=True)
    files.write_json(options.report, {"snapshot": options.snapshot, **report})


def _consume(snapshot, inspection, work):
    """Validation has no patient measurements to consume."""


if __name__ == "__main__":
    main()
