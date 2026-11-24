"""
Unit: exomiser.inspect_interval
Layer: Entry point
Purpose: Run one explicitly named initialized interval before the full loop.
Contract: Use the production initialization and processing functions unchanged.
          No replacement resources or reduced inspection. This is a development
          entry point; python -m exomiser remains the complete interval loop.
"""

import argparse

from .adapters import configuration
from . import dataset_intervals, dataset_processing, exomiser_engine


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--interval", required=True, help="Exact saved interval id, e.g. hg38_2024-02-29")
    arguments = parser.parse_args()
    settings = configuration.read_settings()
    directory = settings["data_root"] / "exomiser"
    datasets = dataset_intervals.initialize(settings["study_date"], directory)
    selected = [interval for interval in datasets["intervals"] if interval["id"] == arguments.interval]

    if len(selected) != 1:
        parser.error("Expected exactly one initialized interval with this id")

    engine = exomiser_engine.initialize(settings["study_date"], directory)
    output = directory / settings["study_date"].isoformat() / "dataset_processing"
    dataset_processing.process(selected, engine, output, deep_inspection=True)


if __name__ == "__main__":
    main()
