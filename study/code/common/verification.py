"""Reuse content verification while the local file identity remains unchanged."""

import hashlib
import re
from pathlib import Path

from . import files


def stamp(path, checksum):
    """Bind an already verified checksum to the file published by its owner."""
    state = Path(path).stat()

    return {"sha256": checksum, "bytes": state.st_size, "mtime_ns": state.st_mtime_ns,
            "ctime_ns": state.st_ctime_ns, "device": state.st_dev, "inode": state.st_ino}


def verify(path, checksum, size, previous=None):
    """Rehash missing or changed stamps; never replace the expected checksum."""
    if not isinstance(checksum, str) or re.fullmatch(r"[0-9a-f]{64}", checksum) is None or type(size) is not int:
        raise ValueError("Invalid file verification receipt")

    current = stamp(path, checksum)

    if current["bytes"] != size:
        raise ValueError("File size differs from its verification receipt: " + str(path))

    # Review note: Bounded checksum caching
    # Avoid rereading multi-gigabyte files only while the owner-controlled local
    # file identity is unchanged. This is a performance cache, not fresh content
    # verification on every call or protection against forged filesystem metadata.
    if isinstance(previous, dict) and all(previous.get(key) == value for key, value in current.items()):
        return current

    if files.digest(path) != checksum:
        raise ValueError("File checksum differs from its verification receipt: " + str(path))

    if stamp(path, checksum) != current:
        raise ValueError("File changed during verification: " + str(path))

    return current


def record(path, checksum, *, md5=None):
    """Save a stamp after the owner has verified and published the payload."""
    current = stamp(path, checksum)

    if md5 is not None:
        current["md5"] = md5

    files.write_json(_record_path(path), current)


def cached(path, checksum, size, *, expected_md5=None):
    """Refresh disposable verification state without changing provenance receipts."""
    record_path = _record_path(path)

    try:
        previous = files.read_json(record_path)

    except (FileNotFoundError, ValueError):
        previous = None

    current = verify(path, checksum, size, previous)
    md5 = previous.get("md5") if isinstance(previous, dict) and previous.get("sha256") == checksum else None

    if expected_md5 is not None:
        if md5 is None:
            with Path(path).open("rb") as source:
                md5 = hashlib.file_digest(source, "md5").hexdigest()

            if stamp(path, checksum) != current:
                raise ValueError("File changed during MD5 verification: " + str(path))

        if md5 != expected_md5:
            raise ValueError("File checksum differs from the expected MD5: " + str(path))

    if md5 is not None:
        current["md5"] = md5

    if current != previous:
        files.write_json(record_path, current)


def identity(path):
    """Read a verified download's identity; unreceipted files require a full hash."""
    path = Path(path)
    record_path = path.with_name(path.name + ".download.json")

    if not record_path.exists():
        return files.identity(path)

    record = files.read_json(record_path)

    if record.get("schema") != 1:
        raise ValueError("Invalid download receipt: " + str(record_path))

    cached(path, record.get("sha256"), record.get("bytes"))

    return {"path": str(path), "sha256": record["sha256"], "bytes": record["bytes"]}


def _record_path(path):
    path = Path(path)

    return path.with_name(path.name + ".verified.json")
