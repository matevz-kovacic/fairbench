"""
Unit: patients.sources.storage
Layer: Adapter
Purpose: Freeze the patient source selection and verify its files on reuse.
Contract: Own only the supplied directory. Publish the ready manifest last,
          through an adjacent temporary file. Never silently replace a freeze.
          The handle describes source archives, not measurement-ready patients.
"""

import hashlib
from datetime import datetime
from pathlib import Path

from common import files
from .models import PatientSources, SourceFile, SourceRelease


def exists(path):
    return path.exists()


def snapshot_path(directory, url):
    return directory / "evidence" / (hashlib.sha256(url.encode()).hexdigest() + ".json")


def evidence(path, url):
    return {
        "url": url,
        **files.identity(path),
        "receipt": files.identity(path.with_name(path.name + ".download.json")),
    }


def acquired_file(asset, path, ownership, expected_sha256):
    identity = files.identity(path)

    if identity["bytes"] != asset["bytes"]:
        raise ValueError("Patient-source file size differs from the publisher: " + asset["name"])

    if expected_sha256 and identity["sha256"] != expected_sha256:
        raise ValueError("Patient-source file differs from the publisher SHA-256: " + asset["name"])

    if asset.get("md5"):
        with path.open("rb") as stream:
            checksum = hashlib.file_digest(stream, "md5").hexdigest()

        if checksum != asset["md5"]:
            raise ValueError("Patient-source file differs from the publisher MD5: " + asset["name"])

    if expected_sha256:
        checksum_basis = "publisher_sha256"

    elif asset.get("md5"):
        checksum_basis = "publisher_md5_and_observed_sha256"

    else:
        checksum_basis = "observed_sha256"

    return {
        "name": asset["name"],
        "url": asset["url"],
        **identity,
        "ownership": ownership,
        "checksum_basis": checksum_basis,
    }


def load(directory, study_date, sources):
    manifest = directory / "sources.json"

    if not manifest.exists():
        return None

    frozen = files.read_json(manifest)

    if (frozen.get("schema"), frozen.get("stage"), frozen.get("study_date"), frozen.get("configuration")) != (
            1, "sources_ready", study_date.isoformat(), sources):
        raise ValueError("Patient-source freeze conflicts with the configuration")

    _check_complete(frozen, study_date, sources)

    for item in frozen["evidence"]:
        _verify(item)
        _verify(item["receipt"])

    for release in frozen["releases"]:
        for item in release["files"]:
            _verify(item)

    return handle(directory, study_date, frozen)


def publish(directory, study_date, configuration, releases, evidence):
    manifest = {
        "schema": 1,
        "stage": "sources_ready",
        "study_date": study_date.isoformat(),
        "date_rule": "Newest published source release available through the study date in UTC.",
        "configuration": configuration,
        "releases": releases,
        "evidence": evidence,
        "limitations": [
            "Source publication dates do not establish individual case eligibility.",
            "Historical release metadata cannot prove unchanged past bytes.",
            "Patient case selection and VCF preparation are subsequent stages.",
        ],
    }
    destination = directory / "sources.json"

    if destination.exists():
        raise ValueError("Patient-source freeze already exists")

    files.write_json(destination, manifest)

    return handle(directory, study_date, manifest)


def handle(directory, study_date, manifest):
    releases = []

    for release in manifest["releases"]:
        held_files = tuple(
            SourceFile(item["name"], Path(item["path"]), item["sha256"], item["bytes"])
            for item in release["files"]
        )
        available_at = datetime.fromisoformat(release["available_at"])
        releases.append(SourceRelease(release["name"], release["version"], available_at, held_files))

    return PatientSources(directory, directory / "sources.json", study_date, tuple(releases))


def _check_complete(frozen, study_date, sources):
    releases = frozen.get("releases", [])

    if [release["name"] for release in releases] != [source["name"] for source in sources] or not frozen.get("evidence"):
        raise ValueError("Patient-source freeze is incomplete")

    for source, release in zip(sources, releases):
        if not isinstance(release.get("id"), str) or not release["id"].isascii() or not release["id"].isdigit():
            raise ValueError("Patient-source freeze contains an invalid release identifier")

        required = source["files"] + ([source["checksums"]] if source.get("checksums") else [])
        actual = [item["name"] for item in release["files"]]

        if sorted(actual) != sorted(required):
            raise ValueError("Patient-source freeze has missing or duplicate required files")

        available = datetime.fromisoformat(release["available_at"])

        if available.tzinfo is None or available.date() > study_date:
            raise ValueError("Patient-source freeze contains a release outside the study date")


def _verify(item):
    path = Path(item["path"])

    if not path.is_file() or path.stat().st_size != item["bytes"] or files.digest(path) != item["sha256"]:
        raise ValueError("Frozen patient-source file changed or disappeared: " + str(path))
