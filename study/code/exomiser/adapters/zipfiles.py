"""
Unit: exomiser.adapters.zipfiles
Layer: Adapter
Purpose: Stream verified ZIP members into atomically published directories.
Contract: Reject traversal, links and duplicate paths; verify complete CRC reads.
          Save SHA-256 identities and verify them on reuse. Interrupted extraction
          remains under .tmp; a published directory always has its inventory.
"""

import hashlib
import json
import shutil
import stat
import time
from pathlib import Path, PurePosixPath
from zipfile import ZipFile

from common import verification


def extract(archive_path, destination, selected=None, *, archive_sha256=None, progress=None):
    destination = Path(destination)
    source_hash = archive_sha256 or verification.identity(archive_path)["sha256"]

    temporary = destination.with_name(destination.name + ".tmp")
    inventory = {}

    with ZipFile(archive_path) as archive:
        members = _members(archive, selected)
        names = {member.filename for member in members}

        if destination.exists():
            return _reuse(destination, source_hash, names)

        _check_tree(temporary, names | {name + ".tmp" for name in names} | {"extraction.json"})
        temporary.mkdir(parents=True, exist_ok=True)
        needed = sum(member.file_size for member in members)

        if shutil.disk_usage(temporary).free < needed + 5 * 2**30:
            raise ValueError({"code": "storage_reserve", "message": "Extraction exceeds the disk reserve.",
                              "context": {"required": needed}})

        for member in members:
            path = temporary / member.filename
            path.parent.mkdir(parents=True, exist_ok=True)
            partial = path.with_name(path.name + ".tmp")
            checksum = hashlib.sha256()
            completed = 0
            reported = time.monotonic()

            if progress is not None:
                progress(member.filename, completed, member.file_size)

            with archive.open(member) as reading, partial.open("wb") as writing:
                for block in iter(lambda: reading.read(4 * 2**20), b""):
                    if shutil.disk_usage(temporary).free < len(block) + 5 * 2**30:
                        raise ValueError({"code": "storage_reserve", "message": "Extraction reached the reserve."})

                    writing.write(block)
                    checksum.update(block)
                    completed += len(block)
                    now = time.monotonic()

                    if progress is not None and now - reported >= 1:
                        progress(member.filename, completed, member.file_size)
                        reported = now

            if partial.stat().st_size != member.file_size:
                raise ValueError("Incomplete archive member")

            partial.replace(path)
            inventory[member.filename] = {"sha256": checksum.hexdigest(), "bytes": member.file_size}

            if progress is not None:
                progress(member.filename, completed, member.file_size)

    record = {"archive_sha256": source_hash, "files": inventory}
    (temporary / "extraction.json").write_text(json.dumps(record, indent=2) + "\n", encoding="utf-8")
    temporary.rename(destination)

    return record


def native_members(archive_path):
    """The native consumers, retaining all transcript sources and gzip companions."""
    with ZipFile(archive_path) as archive:
        return [item.filename for item in archive.infolist() if not item.is_dir() and (
            item.filename.endswith((".h2.db", ".mv.db", ".ser", ".tbi", "_clinvar_whitelist.tsv.gz"))
            or "rw_string" in item.filename
            or (item.filename.endswith("/hp.obo") and "/phenix/" not in item.filename)
        )]


def _members(archive, selected):
    result = []
    seen = set()

    for member in archive.infolist():
        path = PurePosixPath(member.filename)
        mode = member.external_attr >> 16
        invalid = (path.is_absolute() or ".." in path.parts or "\\" in member.filename
                   or ":" in member.filename or any(part.endswith((".", " ")) for part in path.parts)
                   or path.as_posix() != member.filename.rstrip("/")
                   or path.as_posix() == "extraction.json"
                   or any(part.split(".")[0].upper() in {"CON", "PRN", "AUX", "NUL",
                          *["COM" + str(i) for i in range(1, 10)], *["LPT" + str(i) for i in range(1, 10)]}
                          for part in path.parts)
                   or stat.S_ISLNK(mode))

        if invalid:
            raise ValueError({"code": "archive_path_invalid", "context": {"member": member.filename}})

        if member.is_dir():
            continue

        key = member.filename.casefold()

        if key in seen:
            raise ValueError({"code": "archive_duplicate_member", "context": {"member": member.filename}})

        seen.add(key)

        if selected is None or member.filename in selected:
            result.append(member)

    if not result or (selected is not None and len(result) != len(selected)):
        raise ValueError("Archive does not contain the required members")

    return result


def _reuse(destination, source_hash, names):
    _check_tree(destination, names | {"extraction.json"}, complete=True)
    record = json.loads((destination / "extraction.json").read_text(encoding="utf-8"))

    if record["archive_sha256"] != source_hash or set(record["files"]) != names:
        raise ValueError("Existing extraction belongs to different archive bytes")

    for relative, expected in record["files"].items():
        path = (destination / relative).resolve()

        if (not path.is_relative_to(destination.resolve()) or _hash(path) != expected["sha256"]
                or path.stat().st_size != expected["bytes"]):
            raise ValueError("Existing extracted file changed")

    return record


def _check_tree(root, allowed, complete=False):
    for ancestor in (root, *root.parents):
        if ancestor.is_symlink() or ancestor.is_junction():
            raise ValueError("Extraction path contains a link or junction")

    if not root.exists():
        return

    found = set()

    for path in root.rglob("*"):
        if path.is_symlink() or path.is_junction():
            raise ValueError("Extraction contains a link or junction")

        if path.is_file():
            found.add(path.relative_to(root).as_posix())

    if not found <= allowed or (complete and found != allowed):
        raise ValueError("Extraction contains missing or unexpected files")


def _hash(path):
    with Path(path).open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()
