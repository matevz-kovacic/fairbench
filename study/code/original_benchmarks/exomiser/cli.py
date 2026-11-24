"""
Unit: original_benchmarks.exomiser.cli
Layer: Entry point
Purpose: Bind independent subsystem owners for one reviewer command.
Contract: Study phases belong to the top-level coordinator.
"""

import argparse

from . import coordinator, dataset_intervals, engine, execution, fairbench, finalization, measurement, patients, planning, reference, reporting
from .models import Subsystems


def main(argv=None):
    parser = argparse.ArgumentParser(description="Reproduce the public PhEval Exomiser benchmark, then compare eligible original cases with their prepublication data states.")
    parser.add_argument("--profile")
    parser.add_argument("--report-only", action="store_true", help="Recalculate completed reports from saved measurements; no downloads or patient reruns.")
    parser.add_argument("--fairbench-only", action="store_true", help="Verify the completed original reproduction and run its historical comparison without repeating the original replay.")
    parser.add_argument("--resume", action="store_true", help="With --fairbench-only, reuse verified saved temporal measurements instead of repeating completed snapshots.")
    parser.add_argument("--reproduction-only", action="store_true", help="Run only the original reproduction and historical coverage audit.")
    parser.add_argument("--data-root")
    parser.add_argument("--results", dest="results_directory")
    parser.add_argument("--patient", action="append", dest="patient_ids", help="Original input file stem; may be repeated.")
    parser.add_argument("--deep-inspection", action="store_true", help="Also inspect original tie groups and exhaustively compare normalized historical data with their source contents. Software validation only.")
    parser.add_argument("--dry-run", action="store_true", help="Test two fixed original patients, saving the temporal check under fairbench-dry-run.")
    owners = Subsystems(execution, patients, engine, reference, dataset_intervals, planning, measurement, reporting, finalization, fairbench)
    result = coordinator.run(owners, **vars(parser.parse_args(argv)))
    print("Report:", result["results"].directory / "report.html")
    print("Manuscript files:", result["results"].directory / "publication")

    return 0
