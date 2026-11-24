"""Read system-independent patient source, reference and evidence settings."""

from datetime import date
from pathlib import Path
import platform

import yaml

from common import files
from patients.sources import configuration as source_configuration


def read(profile_path=None):
    path = Path(profile_path) if profile_path is not None else Path(__file__).with_name("profile.yaml")
    profile = yaml.safe_load(path.read_text(encoding="utf-8"))

    if not isinstance(profile, dict):
        raise ValueError("Common data profile must be a mapping")

    result = {"patient_sources": source_configuration.read(profile),
              "patient_preparation": _preparation(profile), "novelty": _novelty(profile, path)}
    if 'metadata_as_of' in profile:
        result['metadata_as_of'] = date.fromisoformat(profile['metadata_as_of']).isoformat()
    return result


def _novelty(profile, path):
    settings = profile.get("patients", {}).get("novelty", {})
    result = {}

    for name in ("gene_audit", "reviewed_discoveries", "reviewed_reports"):
        if name not in settings:
            continue

        source = (path.parent / settings[name]).resolve()
        checksum = settings.get(name + "_sha256")

        if not checksum or files.digest(source) != checksum:
            raise ValueError("Shared novelty evidence differs from its pin: " + name)

        result[name] = files.identity(source)

    if "gencc" in settings:
        gencc = settings["gencc"]

        if (not isinstance(gencc, dict) or not isinstance(gencc.get("url"), str) or not gencc["url"].startswith("https://")
                or len(gencc.get("sha256", "")) != 64):
            raise ValueError("GenCC requires an HTTPS URL and SHA-256 pin")

        date.fromisoformat(gencc["available_at"])
        result["gencc"] = dict(gencc)

        if "archive" in gencc:
            archive = (path.parent / gencc["archive"]).resolve()

            if files.digest(archive) != gencc.get("archive_sha256"):
                raise ValueError("Bundled GenCC evidence differs from its pin")

            result["gencc"]["archive"] = files.identity(archive)

    return result


def _preparation(profile):
    settings = profile.get("patients", {}).get("preparation")

    if settings is None:
        return None

    if not isinstance(settings, dict):
        raise _configuration_error("profile_invalid_patient_preparation", "patients.preparation must be a mapping")

    result = dict(settings)

    for key in ("gene_identifiers_sha256", "reference_compressed_sha256", "reference_sha256", "reference_index_sha256"):
        value = result.get(key)

        if not isinstance(value, str) or len(value) != 64 or any(character not in "0123456789abcdef" for character in value):
            raise _configuration_error("profile_invalid_patient_preparation", key + " must be a SHA-256 pin")

    for key in ("gene_identifiers_url", "reference_url"):
        if not isinstance(result.get(key), str) or not result[key].startswith("https://"):
            raise _configuration_error("profile_invalid_patient_preparation", key + " must be an HTTPS source URL")

    try:
        date.fromisoformat(result["gene_identifiers_date"])

    except (KeyError, TypeError, ValueError) as error:
        raise _configuration_error("profile_invalid_patient_preparation", "gene_identifiers_date must be a quoted YYYY-MM-DD date") from error

    command = result.get("normalizer")

    if isinstance(command, dict):
        command = command.get("windows" if platform.system() == "Windows" else "posix")

    if not isinstance(command, list) or not command or any(not isinstance(value, str) or not value for value in command):
        raise _configuration_error("profile_invalid_patient_preparation", "normalizer must be a nonempty argument list")

    result["normalizer"] = command

    return result


def _configuration_error(code, message):
    return ValueError({"code": code, "message": message, "context": {"profile": "common/data/profile.yaml"}})
