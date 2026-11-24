"""
Unit: original_benchmarks.phen2gene.cli
Layer: Entry point
Purpose: Bind concrete independent subsystems and parse the reviewer command.
Contract: All study sequencing belongs to coordinator.py.
"""

import argparse
import sys

from . import coordinator, dataset_intervals, engine, execution, finalization, measurement, patients, planning, reference, reporting
from .models import Subsystems


def main(argv=None):
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")

    parser = argparse.ArgumentParser(description="Reconstruct the original Phen2Gene benchmark with dated knowledge inputs.")
    parser.add_argument("--profile")
    arms = parser.add_mutually_exclusive_group()
    arms.add_argument("--reference-only", action="store_true", help="Measure and freeze reference evidence without historical runs.")
    arms.add_argument("--fairbench-only", action="store_true", help="Run historical comparisons from a verified reference checkpoint.")
    parser.add_argument("--report-only", action="store_true", help="Recalculate completed reports from saved measurements; no downloads or patient reruns.")
    parser.add_argument("--data-root")
    parser.add_argument("--results", dest="results_directory")
    parser.add_argument("--patient", action="append", dest="patient_ids")
    parser.add_argument("--deep-inspection", action="store_true", help="Compare rebuilt term tables with released tables.")
    parser.add_argument("--dry-run", action="store_true", help="Real two-patient software validation; not a research estimate.")
    options = parser.parse_args(argv)
    subsystems = Subsystems(execution, patients, engine, reference, dataset_intervals, planning, measurement, reporting, finalization)
    result = coordinator.run(subsystems, **vars(options))
    print("Results:", result["results"].directory)
    print("Report:", result["results"].directory / "report.html")
    print("Manuscript files:", result["results"].directory / "publication")

    return 0
