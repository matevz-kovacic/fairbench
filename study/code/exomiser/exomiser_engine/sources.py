"""
Unit: exomiser.exomiser_engine.sources
Layer: Adapter
Purpose: Translate saved GitHub release and Git-object responses into clean records.
Contract: Read snapshots and HTTP receipts; perform no downloads or output writes.
          Validate external data here. Normalize timestamps to UTC and stable
          versions to numeric tuples for selection.py. Follow GitHub pagination
          and annotated tags through explicitly validated repository URLs.
          Import no other adapters. Fail with {code, message, context} errors.
"""

import json
import re
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import quote, urlsplit


_API = "https://api.github.com/repos/exomiser/Exomiser"


def release_catalogue_url():
    return _API + "/releases?per_page=100&page=1"


def tag_reference_url(release):
    encoded_tag = quote(release["tag"], safe="")

    return _API + "/git/ref/tags/" + encoded_tag


def source_archive_url(commit):
    return _API + "/zipball/" + commit


def read_release_page(path):
    # Phase 1: Decode the saved API response and its pagination receipt.
    payload = _read_json(path)
    receipt_path = path.with_name(path.name + ".download.json")
    receipt = _object(_read_json(receipt_path), receipt_path)

    # Phase 2: Validate and normalize release records at the external boundary.
    releases = _release_records(payload, path)
    next_url = _next_page(receipt, receipt_path)

    return {"releases": releases, "next_url": next_url}


def read_git_target(path):
    payload = _object(_read_json(path), path)
    target = _object(payload.get("object"), path)
    object_type = _text(target, "type", path)
    commit_or_tag = _text(target, "sha", path)

    if re.fullmatch(r"[0-9a-f]{40}", commit_or_tag) is None:
        raise _error("engine_git_object_invalid", "Expected a full Git object SHA.", path)

    match object_type:
        case "commit":
            return {"commit": commit_or_tag, "next_url": None}

        case "tag":
            return {"commit": None, "next_url": _API + "/git/tags/" + commit_or_tag}

        case _:
            raise _error("engine_git_object_invalid", "Release tag must resolve to a commit.", path)


def _release_records(payload, path):
    if not isinstance(payload, list):
        raise _error("engine_metadata_invalid", "Expected an array of releases.", path)

    records = []

    for value in payload:
        release = _object(value, path)
        tag = _text(release, "tag_name", path)
        version_match = re.fullmatch(r"v?(\d+)\.(\d+)\.(\d+)", tag)
        version = None

        if version_match is not None:
            version = tuple(int(part) for part in version_match.groups())

        published_at = None

        if release.get("published_at") is not None:
            published_at = _timestamp(release, "published_at", path)

        record = {
            "id": _integer(release, "id", path),
            "tag": tag,
            "version": version,
            "draft": _boolean(release, "draft", path),
            "prerelease": _boolean(release, "prerelease", path),
            "published_at": published_at,
            "release_url": _repository_url(release, "html_url", path, "https://github.com/exomiser/Exomiser/releases/tag/"),
            "assets": _assets(release.get("assets"), path),
        }
        records.append(record)

    return records


def _assets(payload, path):
    if not isinstance(payload, list):
        raise _error("engine_metadata_invalid", "Expected an array of release assets.", path)

    assets = []

    for value in payload:
        asset = _object(value, path)
        record = {
            "id": _integer(asset, "id", path),
            "name": _text(asset, "name", path),
            "bytes": _integer(asset, "size", path),
            "url": _repository_url(asset, "browser_download_url", path, "https://github.com/exomiser/Exomiser/releases/download/"),
            "created_at": _timestamp(asset, "created_at", path),
            "updated_at": _timestamp(asset, "updated_at", path),
            "sha256": _asset_digest(asset, path),
        }
        assets.append(record)

    return assets


def _asset_digest(asset, path):
    digest = asset.get("digest")

    if digest is None:
        return None

    if not isinstance(digest, str) or re.fullmatch(r"sha256:[0-9a-f]{64}", digest) is None:
        raise _error("engine_metadata_invalid", "Unsupported or malformed asset digest.", path)

    return digest.removeprefix("sha256:")


def _next_page(receipt, path):
    headers = _text(receipt, "response_headers", path)
    links = re.findall(r'<([^>]+)>;\s*rel="next"', headers)

    if not links:
        return None

    next_url = links[-1]
    address = urlsplit(next_url)
    expected_path = "/repos/exomiser/Exomiser/releases"

    if address.scheme != "https" or address.netloc != "api.github.com" or address.path != expected_path:
        raise _error("engine_pagination_invalid", "Unexpected release pagination URL.", path)

    return next_url


def _read_json(path):
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))

    except (OSError, UnicodeError, ValueError) as error:
        raise _error("engine_metadata_unreadable", "Cannot read saved JSON metadata.", path) from error


def _object(value, path):
    if not isinstance(value, dict):
        raise _error("engine_metadata_invalid", "Expected a metadata object.", path)

    return value


def _text(record, field, path):
    value = record.get(field)

    if not isinstance(value, str) or not value.strip():
        raise _error("engine_metadata_invalid", "Missing or invalid text field: " + field, path)

    return value


def _integer(record, field, path):
    value = record.get(field)

    if type(value) is not int or value < 0:
        raise _error("engine_metadata_invalid", "Missing or invalid integer field: " + field, path)

    return value


def _boolean(record, field, path):
    value = record.get(field)

    if not isinstance(value, bool):
        raise _error("engine_metadata_invalid", "Missing or invalid boolean field: " + field, path)

    return value


def _timestamp(record, field, path):
    value = _text(record, field, path)

    try:
        timestamp = datetime.fromisoformat(value.replace("Z", "+00:00"))

    except ValueError as error:
        raise _error("engine_metadata_invalid", "Invalid timestamp field: " + field, path) from error

    if timestamp.tzinfo is None:
        raise _error("engine_metadata_invalid", "Timestamp has no timezone: " + field, path)

    return timestamp.astimezone(timezone.utc)


def _repository_url(record, field, path, prefix):
    value = _text(record, field, path)

    if not value.startswith(prefix) or any(character.isspace() for character in value):
        raise _error("engine_metadata_invalid", "Unexpected repository URL: " + field, path)

    return value


def _error(code, message, path):
    return ValueError({"code": code, "message": message, "context": {"path": str(path)}})
