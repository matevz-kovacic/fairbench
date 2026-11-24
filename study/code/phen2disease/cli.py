"""
Unit: phen2disease.cli
Layer: Adapter
Purpose: Translate command-line options into a coordinator invocation.
Contract: Parse explicit arguments and map interruption to exit status 130.
          Resource initialization and study execution belong to the coordinator.
"""

import argparse
from pathlib import Path

from .coordinator import run


def main(arguments=None):
    parser = argparse.ArgumentParser(description="Initialize, measure and finalize a Phen2Disease study.")
    parser.add_argument("--profile", type=Path)
    parser.add_argument("--data-root", type=Path, help="Isolated acquisition directory; defaults to the profile data root.")
    parser.add_argument("--results", type=Path, dest="results_directory")
    parser.add_argument("--snapshot", action="append", dest="snapshot_ids")
    parser.add_argument("--patient", action="append", dest="patient_ids")
    parser.add_argument("--deep-inspection", action="store_true", help="Opt-in software validation of native scores and snapshot conversion.")
    options = parser.parse_args(arguments)

    try:
        run(**vars(options))

    except KeyboardInterrupt:
        return 130

    return 0
