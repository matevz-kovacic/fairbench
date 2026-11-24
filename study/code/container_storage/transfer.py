"""Verified first import and atomic export, with resumable per-file receipts."""

import hashlib
import json
import os
import sqlite3
import stat
from contextlib import closing
from pathlib import Path

from common import files


def entries(root, kind):
    if not root.exists():
        return

    if root.resolve() != root.absolute():
        raise ValueError("Storage root contains a link: " + str(root))

    yield from _entries(root, root, kind)


def _entries(directory, root, kind):
    # DirEntry reuses the directory listing's type information across the host bridge.
    with os.scandir(directory) as listing:
        children = sorted(listing, key=lambda item: item.name)

    for child in children:
        path = Path(child.path)
        relative = path.relative_to(root)

        if child.is_symlink() or (os.name == "nt" and path.is_junction()):
            raise ValueError("Storage tree contains a link: " + str(path))

        if child.is_dir(follow_symlinks=False):
            if not scratch(relative, kind):
                yield from _entries(path, root, kind)

            continue

        if not child.is_file(follow_symlinks=False):
            raise ValueError("Storage entry is not a regular file: " + str(path))

        yield relative


def scratch(path, kind):
    parts = path.parts

    if kind == "results":
        return len(parts) == 2 and parts[1] == "processing"

    return len(parts) == 3 and parts[1] == "datasets" and parts[2].startswith("snapshot-")


def own(directory):
    directory.mkdir(parents=True, exist_ok=True)

    if os.name == "posix" and os.geteuid() == 0:
        os.chown(directory, 1000, 1000)


def parents(directory, root, owner):
    path = root

    for part in directory.relative_to(root).parts:
        path = path / part
        created = not path.exists()
        path.mkdir(exist_ok=True)

        if created and os.name == "posix" and os.geteuid() == 0:
            os.chown(path, *owner)


def publish(path, record):
    files.write_json(path, record)

    if os.name == "posix":
        with path.open("rb") as stream:
            os.fsync(stream.fileno())

        descriptor = os.open(path.parent, os.O_RDONLY)

        try:
            os.fsync(descriptor)

        finally:
            os.close(descriptor)


def copy(source, destination, *, owner=None):
    before = source.stat()
    files.require_space(destination, before.st_size)
    digest = hashlib.sha256()

    with files.atomic_file(destination) as temporary:
        with source.open("rb") as reading, temporary.open("wb") as writing:
            while block := reading.read(4 * 2**20):
                writing.write(block)
                digest.update(block)

            writing.flush()
            os.fsync(writing.fileno())

        after = source.stat()

        if (before.st_size, before.st_mtime_ns) != (after.st_size, after.st_mtime_ns):
            raise ValueError("Source changed during storage transfer: " + str(source))

        expected = digest.hexdigest()

        if files.digest(temporary) != expected:
            raise ValueError("Storage transfer checksum mismatch: " + str(source))

        temporary.chmod(stat.S_IMODE(before.st_mode))

        if owner is not None and os.name == "posix" and os.geteuid() == 0:
            os.chown(temporary, *owner)

    return {"bytes": before.st_size, "modified_ns": before.st_mtime_ns, "sha256": expected}


def journal(path):
    records = {}

    if not path.exists():
        return records

    # An interrupted final append is retried; a malformed complete record is an error.
    with path.open("r+b") as stream:
        while line := stream.readline():
            if not line.endswith(b"\n"):
                stream.truncate(stream.tell() - len(line))
                break

            record = json.loads(line)
            records[record.pop("file")] = record

    return records


def seed(identifier, source, destination, kind, control):
    marker = control / (identifier + ".json")

    if marker.exists():
        return

    own(destination)
    control.mkdir(parents=True, exist_ok=True)
    print("Storage | inspecting existing " + identifier, flush=True)
    paths = {path: (source / path).stat() for path in entries(source, kind)}
    required = sum(attributes.st_size for attributes in paths.values())
    log = control / (identifier + ".jsonl")

    if not log.exists() and any(destination.iterdir()):
        raise ValueError("Unmanaged files already occupy the destination: " + str(destination))

    previous = journal(log)
    remaining = sum(attributes.st_size for path, attributes in paths.items() if path.as_posix() not in previous)
    files.require_space(destination, remaining)

    if paths:
        print(f"Storage | importing {identifier} | {len(paths)} files, {required / 2**30:.2f} GiB", flush=True)

    with log.open("a", encoding="utf-8", newline="\n") as receipt:
        for relative, attributes in paths.items():
            original, target = source / relative, destination / relative
            saved = previous.get(relative.as_posix())

            if (saved and saved["bytes"] == attributes.st_size and saved["modified_ns"] == attributes.st_mtime_ns
                    and target.is_file() and target.stat().st_size == saved["bytes"]):
                continue

            parents(target.parent, destination, (1000, 1000))
            record = copy(original, target, owner=(1000, 1000))
            receipt.write(json.dumps({"file": relative.as_posix(), **record}) + "\n")
            receipt.flush()

        os.fsync(receipt.fileno())

    if kind == "results":
        verify_results(destination)

    publish(marker, {"schema": 1, "origin": "import" if paths else "empty", "files": len(paths), "bytes": required})


def verify_results(root):
    for database in root.glob("*/results.sqlite"):
        # A crash may leave a rollback journal. Recover it in the private copy.
        with closing(sqlite3.connect(database)) as connection:
            if connection.execute("PRAGMA integrity_check").fetchall() != [("ok",)]:
                raise ValueError("Imported result database failed integrity check: " + str(database))

    for manifest in root.glob("*/implementation/freeze.json"):
        record = files.read_json(manifest)

        for name, expected in record["files"].items():
            path = manifest.parent / name

            if path.resolve() != path.absolute() or not path.is_relative_to(manifest.parent) or files.digest(path) != expected:
                raise ValueError("Imported frozen implementation differs: " + str(path))


def export(source, destination, control, system, *, project=None):
    destination.mkdir(parents=True, exist_ok=True)
    attributes = project.stat() if project is not None and project.exists() else destination.stat()
    owner = (attributes.st_uid, attributes.st_gid)

    if os.name == "posix" and os.geteuid() == 0:
        os.chown(destination, *owner)

    manifest = control / ("export-" + system + ".json")
    previous = files.read_json(manifest) if manifest.exists() else {}
    current = {}

    paths = sorted(entries(source, "results"), key=lambda path: (path.name in ("manifest.json", "complete.json"), path))

    for relative in paths:
        original, target = source / relative, destination / relative
        attributes = original.stat()
        signature = {"bytes": attributes.st_size, "modified_ns": attributes.st_mtime_ns}
        key = relative.as_posix()

        if previous.get(key) != signature or not target.is_file() or target.stat().st_size != attributes.st_size:
            parents(target.parent, destination, owner)
            copy(original, target, owner=owner)

        current[key] = signature

    files.write_json(manifest, current)


def clear(directory):
    if directory.resolve() != directory.absolute():
        raise ValueError("Reset path contains a link: " + str(directory))

    if not directory.exists():
        return

    for child in directory.iterdir():
        if child.is_dir():
            files.remove_tree(child, root=directory)

        else:
            if child.is_symlink():
                raise ValueError("Reset entry is a link: " + str(child))

            files.delete_file(child)
