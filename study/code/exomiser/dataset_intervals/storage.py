"""
Unit: exomiser.dataset_intervals.storage
Layer: Adapter
Purpose: Persist catalogue evidence and outputs below the supplied system data directory.
Contract: No network or adapter imports. Bind output hashes, source receipts,
          missing source outcomes, study date and implementation hashes in a
          manifest. Write outputs through neighbouring temporary files. Reuse
          only source snapshots whose bytes still match the previous manifest.
          Never use catalogue-review.tsv or its manifest as production inputs.
          Raise ValueError({code, message, context}) on persistence failures.
"""

import hashlib
import json
from pathlib import Path

from .. import serialization


def prepare(study_date, data_directory):
    # Phase 1: Locate and create the date-specific artifact directory.
    root = _prepare_directory(study_date, data_directory)

    # Phase 2: Verify the previous source freeze, when one exists.
    return _context(root, study_date)


def snapshot_path(context, request):
    # Phase 1: Use the source URL as a stable collision-resistant cache identity.
    return _snapshot_path(context["root"], request)


def source_record(context, path, request):
    # Phase 1: Read the successful transfer receipt and bind it to this source.
    return _source_record(context["root"], path, request)


def publish(context, rows, plan, sources, missing_sources, notes):
    # Phase 1: Save dates, complete processing inputs and a readable interval table.
    outputs = _write_outputs(context["root"], rows, plan)

    # Phase 2: Publish a manifest after every output is complete.
    _write_manifest(context, outputs, sources, missing_sources, notes)


def _prepare_directory(study_date, data_directory):
    root = data_directory / study_date.isoformat() / "dataset_intervals"

    try:
        (root / "evidence").mkdir(parents=True, exist_ok=True)

    except OSError as error:
        raise _error("catalogue_directory_failed", "Cannot prepare the artifact directory.", root) from error

    return root


def _context(root, study_date):
    manifest_path = root / "manifest.json"
    context = {"root": root, "study_date": study_date.isoformat(), "missing_sources": []}

    if not manifest_path.exists():
        return context

    # Phase 1: Read and validate the previous manifest at the storage boundary.
    manifest = _read_json(manifest_path)
    _validate_manifest(manifest, context["study_date"], manifest_path)

    # Phase 2: Verify frozen evidence before reusing the recorded source outcomes.
    _verify_sources(root, manifest["sources"])
    context["missing_sources"] = manifest.get("missing_sources", [])

    return context


def _validate_manifest(manifest, study_date, manifest_path):
    if manifest.get("study_date") != study_date:
        raise _error("catalogue_date_conflict", "Manifest belongs to another study date.", manifest_path)

    frozen_sources = manifest.get("sources")

    if not isinstance(frozen_sources, list):
        raise _error("catalogue_manifest_invalid", "Manifest must contain a source list.", manifest_path)

    missing_sources = manifest.get("missing_sources", [])

    if not isinstance(missing_sources, list):
        raise _error("catalogue_manifest_invalid", "Invalid missing-source records.", manifest_path)

    for source_url in missing_sources:
        if not isinstance(source_url, str):
            raise _error("catalogue_manifest_invalid", "Invalid missing-source records.", manifest_path)


def _verify_sources(root, sources):
    for source in sources:
        _verify_source(root, source)


def _verify_source(root, source):
    if not isinstance(source, dict) or not isinstance(source.get("path"), str):
        raise _error("catalogue_manifest_invalid", "Invalid source record.", root)

    relative = Path(source["path"])

    if relative.is_absolute() or ".." in relative.parts:
        raise _error("catalogue_manifest_invalid", "Source path escapes the artifact directory.", root)

    path = root / relative

    if _digest(path) != source.get("sha256"):
        raise _error("catalogue_evidence_changed", "Frozen source bytes have changed.", path)

    receipt = path.with_name(path.name + ".download.json")

    if _digest(receipt) != source.get("receipt_sha256"):
        raise _error("catalogue_evidence_changed", "Frozen source receipt has changed.", receipt)


def _snapshot_path(root, request):
    identity = hashlib.sha256(request["url"].encode("utf-8")).hexdigest()

    return root / "evidence" / (request["kind"] + "-" + identity + ".snapshot")


def _source_record(root, path, request):
    receipt_path = path.with_name(path.name + ".download.json")
    receipt = _read_json(receipt_path)

    return {
        "kind": request["kind"],
        "url": request["url"],
        "path": path.relative_to(root).as_posix(),
        "sha256": _digest(path),
        "receipt_sha256": _digest(receipt_path),
        "retrieved_at": receipt.get("retrieved_at"),
    }


def _write_catalogue(root, rows):
    columns = [
        "release", "component", "publication_date", "publication_method",
        "publication_confidence", "publication_is_estimate", "publication_details",
        "download_urls", "checksum_urls", "sha256", "announcement_date",
        "available_by", "date_basis", "evidence_urls", "evidence_files", "notes",
    ]
    path = root / "releases.tsv"
    _write_text(path, serialization.tsv_text(rows, columns))

    return path


def _write_outputs(root, rows, plan):
    catalogue_path = _write_catalogue(root, rows)
    plan_path = root / "intervals.json"
    _write_text(plan_path, serialization.json_text(plan))
    table_path = _write_interval_table(root, plan)

    return {
        "catalogue": {"path": catalogue_path.name, "sha256": _digest(catalogue_path), "records": len(rows)},
        "plan": {"path": plan_path.name, "sha256": _digest(plan_path), "intervals": len(plan["intervals"])},
        "interval_table": {"path": table_path.name, "sha256": _digest(table_path)},
    }


def _write_interval_table(root, plan):
    rows = []

    for interval in plan["intervals"]:
        genome = plan["resources"][interval["genome_resource"]]
        phenotype = plan["resources"][interval["phenotype_resource"]]
        row = interval | {
            "genome_urls": ";".join(genome["download_urls"]),
            "phenotype_urls": ";".join(phenotype["download_urls"]),
        }
        rows.append(row)

    columns = [
        "id", "assembly", "start_inclusive", "end_exclusive", "genome_resource",
        "phenotype_resource", "start_is_estimate", "end_is_estimate", "genome_urls", "phenotype_urls",
    ]
    path = root / "intervals.tsv"
    _write_text(path, serialization.tsv_text(rows, columns))

    return path


def _write_manifest(context, outputs, sources, missing_sources, notes):
    implementation = {}

    for path in sorted(Path(__file__).parent.glob("*.py")):
        implementation[path.name] = _digest(path)

    implementation["../serialization.py"] = _digest(Path(__file__).parent.parent / "serialization.py")

    manifest = {
        "schema": 1,
        "stage": "intervals_ready",
        "study_date": context["study_date"],
        **outputs,
        "sources": sorted(sources, key=lambda source: (source["kind"], source["url"])),
        "missing_sources": sorted(set(missing_sources)),
        "notes": sorted(set(notes)),
        "implementation_sha256": implementation,
    }

    manifest_path = context["root"] / "manifest.json"
    manifest_text = serialization.json_text(manifest)
    _write_text(manifest_path, manifest_text)


def _read_json(path):
    try:
        content = json.loads(path.read_text(encoding="utf-8"))

    except (OSError, ValueError, UnicodeError) as error:
        raise _error("catalogue_metadata_unreadable", "Cannot read JSON metadata.", path) from error

    if not isinstance(content, dict):
        raise _error("catalogue_metadata_invalid", "Expected a JSON object.", path)

    return content


def _write_text(path, text):
    temporary = path.with_name(path.name + ".tmp")

    try:
        temporary.write_text(text, encoding="utf-8", newline="\n")
        temporary.replace(path)

    except OSError as error:
        raise _error("catalogue_write_failed", "Cannot publish the artifact.", path) from error


def _digest(path):
    try:
        with path.open("rb") as source:
            return hashlib.file_digest(source, "sha256").hexdigest()

    except OSError as error:
        raise _error("catalogue_hash_failed", "Cannot verify artifact bytes.", path) from error


def _error(code, message, path):
    return ValueError({"code": code, "message": message, "context": {"path": str(path)}})
