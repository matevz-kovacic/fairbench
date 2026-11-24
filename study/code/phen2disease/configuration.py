"""Read the explicit cutoff and the fixed released Phen2Disease scoring policy."""

from datetime import date
from pathlib import Path

import yaml

from common.data import configuration as shared_configuration


def read_settings(profile=None):
    path = Path(profile or Path(__file__).with_name("profile.yaml")).resolve()
    value = yaml.safe_load(path.read_text(encoding="utf-8"))
    analysis = value["analysis"]

    if (analysis["mode"] != "released_integrated" or analysis["candidates"] != "snapshot_disease_associated_genes"
            or analysis["similarity"] != "released_lin_strict_ancestors"):
        raise ValueError("This study fixes the released patient-plus-double Phen2Disease model")

    if type(analysis["similarity_cache_pairs"]) is not int or analysis["similarity_cache_pairs"] < 1:
        raise ValueError("similarity_cache_pairs must be a positive integer")

    return {"study_date": date.fromisoformat(value["study"]["as_of"]),
            "data_root": _path(path, value["data"]["root"]), "analysis": analysis,
            "common": shared_configuration.read(_path(path, value["common"])),
            "resources": _path(path, value["resources"])}


def _path(profile, value):
    if not isinstance(value, str) or not value or "\\" in value or ":" in value or Path(value).is_absolute():
        raise ValueError("Profile paths must be portable relative paths")

    return (profile.parent / value).resolve()
