"""Independent common-data preparation, completed before measurement services start."""

import argparse
from datetime import date
from pathlib import Path
from tempfile import TemporaryDirectory

import yaml

from common.progress import Reporter
from . import initialize


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data-root", type=Path, default=Path(__file__).resolve().parents[2] / "data")
    parser.add_argument("--study-date", type=date.fromisoformat)
    options = parser.parse_args(argv)
    profile = yaml.safe_load(Path(__file__).with_name("profile.yaml").read_text(encoding="utf-8"))
    study_date = options.study_date or date.fromisoformat(profile["study_date"])
    directory = options.data_root.resolve()

    # Progress belongs to this process; repeated or competing preparers do not
    # modify a shared status file while measurements read their completed inputs.
    with TemporaryDirectory(prefix="fairbench-preparation-") as temporary:
        with Reporter(temporary) as reporter:
            initialize(study_date, directory, reporter=reporter)
            reporter.update("complete", stage="common data prepared")

    return 0
