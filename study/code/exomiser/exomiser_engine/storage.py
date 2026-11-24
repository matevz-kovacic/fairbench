"""
Unit: exomiser.exomiser_engine.storage
Layer: Adapter
Purpose: Persist engine-selection evidence and the frozen engine.json manifest.
Contract: Use <supplied system data directory>/<study date>/exomiser_engine.
          Own local filesystem I/O; import no other adapters. Verify frozen source
          and HTTP receipt hashes before reuse. Write JSON through an adjacent
          temporary file and rename. An existing selection cannot change silently.
          This stage records metadata only; no engine installation is claimed.
          Raise ValueError({code, message, context}) for persistence failures.
"""

import hashlib
import json
from pathlib import Path


def prepare(study_date, data_directory):
    # Phase 1: Locate the subsystem's date-specific evidence directory.
    root = _prepare_directory(study_date, data_directory)

    # Phase 2: Verify any previously frozen selection and its source snapshots.
    frozen = _read_frozen_selection(root, study_date)

    return {"root": root, "study_date": study_date.isoformat(), "frozen": frozen}


def snapshot_path(context, url):
    identity = hashlib.sha256(url.encode("utf-8")).hexdigest()

    return context["root"] / "evidence" / (identity + ".json")


def source_record(context, path, url):
    receipt_path = path.with_name(path.name + ".download.json")

    return {
        "url": url,
        "path": path.relative_to(context["root"]).as_posix(),
        "sha256": _digest(path),
        "receipt_sha256": _digest(receipt_path),
    }


def publish(context, release, distribution, commit, evidence):
    # Phase 1: Describe the selected engine and the evidence that selected it.
    manifest = _manifest(context, release, distribution, commit, evidence)

    # Phase 2: Preserve the existing selection or atomically publish the first one.
    return _publish_selection(context, manifest)


def _prepare_directory(study_date, data_directory):
    root = data_directory / study_date.isoformat() / "exomiser_engine"

    try:
        (root / "evidence").mkdir(parents=True, exist_ok=True)

    except OSError as error:
        raise _error("engine_directory_failed", "Cannot prepare the engine evidence directory.", root) from error

    return root


def _read_frozen_selection(root, study_date):
    path = root / "engine.json"

    if not path.exists():
        return None

    manifest = _read_json(path)

    if manifest.get("schema") != 1 or manifest.get("stage") != "metadata_selected":
        raise _error("engine_manifest_invalid", "Unsupported engine manifest schema or stage.", path)

    if manifest.get("study_date") != study_date.isoformat():
        raise _error("engine_date_conflict", "Engine manifest belongs to another study date.", path)

    evidence = manifest.get("evidence")

    if not isinstance(evidence, list) or not evidence:
        raise _error("engine_manifest_invalid", "Engine manifest must identify its source evidence.", path)

    for source in evidence:
        _verify_source(root, source)

    return manifest


def _verify_source(root, source):
    if not isinstance(source, dict) or not isinstance(source.get("url"), str):
        raise _error("engine_manifest_invalid", "Invalid source evidence record.", root)

    path = snapshot_path({"root": root}, source["url"])
    expected_relative_path = path.relative_to(root).as_posix()

    if source.get("path") != expected_relative_path:
        raise _error("engine_manifest_invalid", "Source path does not match its URL identity.", root)

    if _digest(path) != source.get("sha256"):
        raise _error("engine_evidence_changed", "Frozen source bytes have changed.", path)

    receipt_path = path.with_name(path.name + ".download.json")

    if _digest(receipt_path) != source.get("receipt_sha256"):
        raise _error("engine_evidence_changed", "Frozen HTTP receipt has changed.", receipt_path)


def _manifest(context, release, distribution, commit, evidence):
    version_text = ".".join(str(part) for part in release["version"])
    source_url = "https://api.github.com/repos/exomiser/Exomiser/zipball/" + commit
    implementation = _implementation_hashes()

    return {
        "schema": 1,
        "stage": "metadata_selected",
        "study_date": context["study_date"],
        "date_rule": "Include publications through the end of the study date in UTC.",
        "selection_rule": "Highest numeric stable version; exclude drafts and prereleases.",
        "version": version_text,
        "release_id": release["id"],
        "tag": release["tag"],
        "published_at": release["published_at"].isoformat(),
        "release_url": release["release_url"],
        "source": {
            "commit": commit,
            "url": source_url,
        },
        "distribution": {
            "asset_id": distribution["id"],
            "name": distribution["name"],
            "url": distribution["url"],
            "bytes": distribution["bytes"],
            "sha256": distribution["sha256"],
            "created_at": distribution["created_at"].isoformat(),
            "updated_at": distribution["updated_at"].isoformat(),
        },
        "evidence": evidence,
        "implementation_sha256": implementation,
        "limitations": [
            "A release timestamp does not prove that today's asset bytes or tag target existed unchanged on that date.",
            "A missing publisher SHA-256 remains null until acquisition records and freezes the downloaded bytes.",
            "Engine archives, installation, runtime and supporting resources have not been acquired at this stage.",
        ],
    }


def _implementation_hashes():
    hashes = {}

    for path in sorted(Path(__file__).parent.glob("*.py")):
        hashes[path.name] = _digest(path)

    return hashes


def _publish_selection(context, manifest):
    path = context["root"] / "engine.json"
    frozen = context["frozen"]

    if frozen is None:
        _write_json(path, manifest)

        return manifest

    frozen_selection = {key: value for key, value in frozen.items() if key != "implementation_sha256"}
    current_selection = {key: value for key, value in manifest.items() if key != "implementation_sha256"}

    if frozen_selection != current_selection:
        raise _error("engine_selection_conflict", "Recomputed selection differs from the frozen engine manifest.", path)

    return frozen


def _read_json(path):
    try:
        content = json.loads(path.read_text(encoding="utf-8"))

    except (OSError, UnicodeError, ValueError) as error:
        raise _error("engine_manifest_unreadable", "Cannot read the engine manifest.", path) from error

    if not isinstance(content, dict):
        raise _error("engine_manifest_invalid", "Expected an engine manifest object.", path)

    return content


def _write_json(path, content):
    temporary = path.with_name(path.name + ".tmp")
    text = json.dumps(content, indent=2, sort_keys=True) + "\n"

    try:
        temporary.write_text(text, encoding="utf-8", newline="\n")
        temporary.replace(path)

    except OSError as error:
        raise _error("engine_manifest_write_failed", "Cannot publish the engine manifest.", path) from error


def _digest(path):
    try:
        with path.open("rb") as stream:
            digest = hashlib.file_digest(stream, "sha256")

    except OSError as error:
        raise _error("engine_hash_failed", "Cannot verify artifact bytes.", path) from error

    return digest.hexdigest()


def _error(code, message, path):
    return ValueError({"code": code, "message": message, "context": {"path": str(path)}})
