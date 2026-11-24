"""
Unit: patients.sources.sources
Layer: Adapter
Purpose: Decode versioned patient-source catalogues at the external-data boundary.
Contract: Read saved responses only. Validate repository boundaries, UTC dates,
          file identities and pagination. A declared paper date alone cannot
          establish when a repository record became available.
"""

import json
import re
from datetime import date, datetime, timezone
from pathlib import PurePosixPath
from urllib.parse import urlsplit


def catalogue_url(source):
    match source["kind"]:
        case "github_release":
            return "https://api.github.com/repos/" + source["repository"] + "/releases?per_page=100&page=1"

        case "zenodo_record":
            return "https://zenodo.org/api/records/" + str(source["record"]) + "/versions"

        case _:
            raise ValueError("Unsupported patient-source provider: " + source["kind"])


def read_page(path, source):
    payload = json.loads(path.read_text(encoding="utf-8"))

    match source["kind"]:
        case "github_release":
            if not isinstance(payload, list):
                raise ValueError("GitHub release catalogue must be an array")

            records = [_github(row, source) for row in payload if _stable(row)]
            receipt = json.loads(path.with_name(path.name + ".download.json").read_text(encoding="utf-8"))
            links = re.findall(r'<([^>]+)>;\s*rel="next"', receipt["response_headers"])
            next_url = links[-1] if links else None

        case "zenodo_record":
            records = [_zenodo(row) for row in payload["hits"]["hits"] if row.get("status") == "published"]
            next_url = payload.get("links", {}).get("next")

    if next_url:
        expected, actual = urlsplit(catalogue_url(source)), urlsplit(next_url)

        if (actual.scheme, actual.netloc, actual.path) != (expected.scheme, expected.netloc, expected.path):
            raise ValueError("Patient-source pagination leaves the configured catalogue")

    return records, next_url


def check_catalogue(records, source):
    identifiers = [record["id"] for record in records]

    if len(identifiers) != len(set(identifiers)):
        raise ValueError("Patient-source catalogue repeats a release")

    if source["kind"] == "zenodo_record":
        seed = next((record for record in records if record["id"] == str(source["record"])), None)

        if seed is None or any(record["family"] != seed["family"] for record in records):
            raise ValueError("Zenodo versions do not belong to the configured source family")


def _stable(row):
    if not isinstance(row.get("draft"), bool) or not isinstance(row.get("prerelease"), bool):
        raise ValueError("GitHub release stability flags are invalid")

    return not row["draft"] and not row["prerelease"]


def _github(row, source):
    prefix = "https://github.com/" + source["repository"] + "/releases/download/"
    assets = []

    for asset in row["assets"]:
        digest = asset.get("digest")

        if digest is not None and re.fullmatch(r"sha256:[0-9a-f]{64}", digest) is None:
            raise ValueError("Unsupported GitHub asset digest")

        assets.append({
            "name": filename(asset["name"]),
            "url": _url(asset["browser_download_url"], prefix),
            "bytes": _size(asset["size"]),
            "sha256": digest.removeprefix("sha256:") if digest else None,
            "created_at": _timestamp(asset["created_at"]),
            "updated_at": _timestamp(asset["updated_at"]),
        })

    return {
        "id": _identifier(row["id"]),
        "version": _text(row["tag_name"]),
        "available_at": _timestamp(row["published_at"]),
        "availability_basis": "GitHub release publication timestamp",
        "files": assets,
    }


def _zenodo(row):
    identity = _identifier(row["id"])
    created = datetime.fromisoformat(_timestamp(row["created"]))
    publication = date.fromisoformat(row["metadata"]["publication_date"])
    available = max(created, datetime.combine(publication, datetime.min.time(), tzinfo=timezone.utc))
    assets = []

    for asset in row["files"]:
        checksum = asset["checksum"]

        if re.fullmatch(r"md5:[0-9a-f]{32}", checksum) is None:
            raise ValueError("Unsupported Zenodo file checksum")

        assets.append({
            "name": filename(asset["key"]),
            "bytes": _size(asset["size"]),
            "md5": checksum[4:],
            "url": _url(asset["links"]["self"], "https://zenodo.org/api/records/" + identity + "/files/"),
        })

    return {
        "id": identity,
        "family": _identifier(row["conceptrecid"]),
        "version": _text(row["metadata"].get("version") or identity),
        "available_at": available.isoformat(),
        "availability_basis": "Both repository-record creation and declared publication date are within the cutoff",
        "files": assets,
    }


def checksums(path):
    values = {}

    for line in path.read_text(encoding="utf-8").splitlines():
        match = re.fullmatch(r"([0-9a-f]{64}) [ *](.+)", line)

        if match is None:
            raise ValueError("Malformed patient-source SHA256SUMS entry")

        name = filename(match[2])

        if name in values:
            raise ValueError("Duplicate patient-source checksum")

        values[name] = match[1]

    return values


def _timestamp(value):
    parsed = datetime.fromisoformat(_text(value).replace("Z", "+00:00"))

    if parsed.tzinfo is None:
        raise ValueError("Patient-source timestamp lacks a timezone")

    return parsed.astimezone(timezone.utc).isoformat()


def filename(value):
    value = _text(value)

    if (PurePosixPath(value).name != value or value in (".", "..") or value.endswith((".", " "))
            or any(c in value for c in '\\:\x00<>"|?*') or any(ord(c) < 32 for c in value)):
        raise ValueError("Unsafe patient-source filename")

    return value


def _url(value, prefix):
    value = _text(value)

    if (not value.startswith(prefix) or any(c.isspace() for c in value)
            or ".." in urlsplit(value).path.split("/") or urlsplit(value).fragment):
        raise ValueError("Patient-source URL leaves its configured repository")

    return value


def _identifier(value):
    value = str(value)

    if not value.isascii() or not value.isdigit():
        raise ValueError("Invalid patient-source record identifier")

    return value


def _size(value):
    if type(value) is not int or value <= 0:
        raise ValueError("Invalid patient-source file size")

    return value


def _text(value):
    if not isinstance(value, str) or not value.strip():
        raise ValueError("Missing patient-source text field")

    return value
