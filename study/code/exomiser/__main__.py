"""
Unit: exomiser.__main__
Layer: Entry point
Purpose: Start the Exomiser coordinator with python -m exomiser.
Contract: Delegate to run(); the study date comes from the profile.
"""

from .coordinator import run
import argparse
from pathlib import Path


def main(arguments=None):
    parser = argparse.ArgumentParser(description="Initialize, measure and finalize an Exomiser study.")
    parser.add_argument("--profile", type=Path)
    parser.add_argument("--data-root", type=Path, help="Isolated acquisition directory; defaults to the profile data root.")
    parser.add_argument("--results", type=Path, dest="results_directory")
    parser.add_argument("--snapshot", action="append", dest="snapshot_ids")
    parser.add_argument("--patient", action="append", dest="patient_ids")
    options = parser.parse_args(arguments)

    try:
        run(**vars(options))

    except KeyboardInterrupt:
        return 130

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
