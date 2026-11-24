"""
Unit: exomiser.adapters.configuration
Layer: Adapter
Purpose: Read and validate the study date and shared data root from the YAML profile.
Contract: Locate profile.yaml relative to this module, independently of the
          working directory. Resolve the relative data root against the profile's
          directory. Return ordinary settings with a date and Path; never consult
          the clock. The main coordinator chooses the system's subdirectory.
          Failures raise ValueError with a {code, message, context} payload.
          No downloads, writes or fallback dates. Requires PyYAML.
"""

from datetime import date
from pathlib import Path

import yaml

from common.data import configuration as common_configuration


def read_settings(profile_path=None):
    # Phase 1: Load the profile beside the Exomiser coordinator.
    profile_path = Path(profile_path).resolve() if profile_path is not None else _profile_path()
    profile = _load_profile(profile_path)

    # Phase 2: Validate the fixed date and resolve the shared storage location.
    study = _study_section(profile)
    study_date = _parse_study_date(study)
    data_root = _parse_data_root(profile, profile_path)

    common_profile = profile.get("common")

    if common_profile is None:
        raise _configuration_error("profile_invalid_common", "common must name the shared data profile")

    common_settings = common_configuration.read(_relative_path(common_profile, profile_path, "common"))
    cache_manifest = profile.get("data", {}).get("local_manifest")
    if cache_manifest is not None:
        cache_manifest = _relative_path(cache_manifest, profile_path, "data.local_manifest")

    return {"study_date": study_date, "data_root": data_root,
            "common": common_settings, "cache_manifest": cache_manifest}


def _profile_path():
    subsystem_directory = Path(__file__).parent.parent

    return subsystem_directory / "profile.yaml"


def _load_profile(profile_path):
    try:
        profile_text = profile_path.read_text(encoding="utf-8")

    except (OSError, UnicodeError) as error:
        raise _configuration_error(
            "profile_unreadable", "Cannot read the Exomiser profile."
        ) from error

    try:
        return yaml.safe_load(profile_text)

    except yaml.YAMLError as error:
        raise _configuration_error(
            "profile_invalid_yaml", "The Exomiser profile is not valid YAML."
        ) from error


def _study_section(profile):
    if not isinstance(profile, dict):
        raise _configuration_error(
            "profile_invalid_structure", "The profile must contain a study mapping."
        )

    study = profile.get("study")

    if not isinstance(study, dict):
        raise _configuration_error(
            "profile_invalid_structure", "The study section must be a mapping."
        )

    return study


def _parse_study_date(study):
    date_text = study.get("as_of")

    if not isinstance(date_text, str):
        raise _configuration_error(
            "profile_invalid_date", "study.as_of must be a quoted YYYY-MM-DD date."
        )

    try:
        study_date = date.fromisoformat(date_text)

    except ValueError as error:
        raise _configuration_error(
            "profile_invalid_date", "study.as_of must be a valid YYYY-MM-DD date."
        ) from error

    if study_date.isoformat() != date_text:
        raise _configuration_error(
            "profile_invalid_date", "study.as_of must use YYYY-MM-DD format."
        )

    return study_date


def _parse_data_root(profile, profile_path):
    data = profile.get("data")

    if not isinstance(data, dict):
        raise _configuration_error("profile_invalid_data_root", "The data section must be a mapping.")

    root_text = data.get("root")

    return _relative_path(root_text, profile_path, "data.root")


def _relative_path(root_text, profile_path, field):

    if not isinstance(root_text, str) or not root_text.strip() or "\x00" in root_text:
        raise _configuration_error("profile_invalid_path", field + " must name a relative path.")

    relative_root = Path(root_text)

    if relative_root.is_absolute() or relative_root.drive or relative_root.anchor or "\\" in root_text or ":" in root_text:
        raise _configuration_error("profile_invalid_path", field + " must use a portable relative path with forward slashes.")

    try:
        return (profile_path.parent / relative_root).resolve()

    except (OSError, RuntimeError, ValueError) as error:
        raise _configuration_error("profile_invalid_path", "Cannot resolve " + field + ".") from error


def _configuration_error(code, message):
    context = {"profile": "exomiser/profile.yaml"}
    payload = {"code": code, "message": message, "context": context}

    return ValueError(payload)
