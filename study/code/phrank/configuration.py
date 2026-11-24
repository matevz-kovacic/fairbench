"""Read the explicit cutoff and fixed phenotype-only analysis policy."""

from datetime import date
from pathlib import Path

import yaml

from common.data import configuration as shared_configuration


def read_settings(profile=None):
    path = Path(profile or Path(__file__).with_name("profile.yaml")).resolve()
    value = yaml.safe_load(path.read_text(encoding="utf-8"))
    analysis = value["analysis"]
    expected = {"mode": "direct_gene", "candidates": "snapshot_annotated_genes",
                "normalized": False, "baseline": False}

    if analysis != expected:
        raise ValueError("This study fixes native Phrank direct-gene scoring and all snapshot-annotated candidates")

    return {"study_date": date.fromisoformat(value["study"]["as_of"]),
            "data_root": _path(path, value["data"]["root"]), "analysis": analysis,
            "common": shared_configuration.read(_path(path, value["common"])),
            "resources": _path(path, value["resources"])}


def _path(profile, value):
    if not isinstance(value, str) or not value or "\\" in value or ":" in value or Path(value).is_absolute():
        raise ValueError("Profile paths must be portable relative paths")

    return (profile.parent / value).resolve()
