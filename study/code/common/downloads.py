"""
Unit: common.downloads
Layer: Adapter
Purpose: Verify prior downloads and import verified copies into a supplied cache.
Contract: Read local files only, never modify or delete borrowed archives. Record
          verification in the caller's evidence directory. New transfers belong
          to the HTTP adapter; this adapter never imports or calls it.
          Imported copies have explicit local-copy receipts understood by HTTP
          reuse. Publish their verified bytes atomically; retain original files.
"""

import hashlib
from pathlib import Path

from . import files, verification


def borrowed(url, expected_sha256, local_sources, evidence_directory):
    candidate = local_sources.get(url)

    if candidate is None or not Path(candidate["path"]).is_file():
        return None

    path = Path(candidate["path"])

    with path.open("rb") as stream:
        checksum = hashlib.file_digest(stream, "sha256").hexdigest()

    if checksum != candidate["sha256"] or (expected_sha256 and checksum != expected_sha256):
        raise ValueError({"code": "local_archive_hash_mismatch", "message": "Previously downloaded bytes differ from their pin.",
                          "context": {"path": str(path), "measured": checksum}})

    size = path.stat().st_size

    if candidate.get("bytes") is not None and size != candidate["bytes"]:
        raise ValueError({"code": "local_archive_size_mismatch", "context": {"path": str(path)}})

    evidence_directory = Path(evidence_directory)
    evidence_directory.mkdir(parents=True, exist_ok=True)
    receipt = evidence_directory / (hashlib.sha256(url.encode()).hexdigest() + ".borrowed.json")
    files.write_json(receipt, {"source_url": url, "path": str(path), "sha256": checksum,
                               "bytes": size, "ownership": "borrowed", "verified": True})

    return path


def import_file(url, source, destination, expected_sha256):
    """Install verified local bytes with a receipt that permits later offline reuse."""
    source, destination = Path(source), Path(destination)
    if destination.exists():
        raise ValueError("Import destination already exists: " + str(destination))
    identity = files.identity(source)
    if identity["sha256"] != expected_sha256:
        raise ValueError("Local import source differs from its pin: " + str(source))
    receipt = {"schema": 1, "source_url": url, "page": False, "bytes": identity["bytes"],
               "sha256": expected_sha256, "acquisition": "verified_local_copy", "copied_from": str(source)}
    files.write_json(destination.with_name(destination.name + ".download.json"), receipt)
    files.copy_atomic(source, destination, expected_sha256=expected_sha256)
    verification.record(destination, expected_sha256)

    return destination
