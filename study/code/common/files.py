"""
Unit: common.files
Layer: Adapter
Purpose: Atomic publication, content identities and bounded file operations.
Contract: Explicit paths; streaming hashes and writes; no network or other
          adapters. Publication uses adjacent .tmp files. Never rewrite a pin.
"""

import hashlib
import json
import shutil
from contextlib import contextmanager
from pathlib import Path


FILE_WRITE_RESERVE = 5 * 2**30


def digest(path):
    with Path(path).open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def identity(path):
    return {"path": str(path), "sha256": digest(path), "bytes": Path(path).stat().st_size}


def write_json(path, value):
    text = json.dumps(value, indent=2, sort_keys=True) + "\n"
    with atomic_file(path) as temporary:
        temporary.write_text(text, encoding="utf-8", newline="\n")


@contextmanager
def atomic_file(path):
    """Publish a completed adjacent temporary file, cleaning it on every exit.

    The caller must close its writers before leaving the context. The destination
    stays intact if writing or publication fails. Callers serialize writes to the
    same destination; this context does not provide a cross-process lock.
    """
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + ".tmp")
    failure = None
    try:
        yield temporary
        temporary.replace(path)
    except BaseException as error:
        failure = error
        raise
    finally:
        delete_files((temporary,), failure=failure)


def read_json(path):
    return json.loads(Path(path).read_text(encoding="utf-8"))


def delete_file(path, *, missing_ok=False):
    Path(path).unlink(missing_ok=missing_ok)


def delete_files(paths, *, failure=None):
    """Delete explicit file paths, ignoring absent files and attempting every path.

    Attach cleanup errors to an existing failure without replacing it. Otherwise
    raise the first cleanup error after all paths have been attempted. Directories
    are never removed recursively; the caller owns the cleanup scope and timing.
    """
    cleanup_failure = None

    for path in paths:
        try:
            delete_file(path, missing_ok=True)

        except OSError as error:
            primary = failure if failure is not None else cleanup_failure

            if primary is not None:
                primary.add_note("Could not delete file " + str(path) + ": " + str(error))
                continue

            cleanup_failure = error

    if cleanup_failure is not None:
        raise cleanup_failure


def require_space(path, additional=0):
    path = Path(path).resolve()

    while not path.exists():
        if path.parent == path:
            raise ValueError("No accessible filesystem ancestor: " + str(path))
        path = path.parent

    free = shutil.disk_usage(path).free

    if free < FILE_WRITE_RESERVE + additional:
        raise ValueError({"code": "storage_reserve", "message": "Insufficient free space above the 5 GiB reserve.",
                          "context": {"free": free, "additional": additional, "path": str(path)}})


def copy_atomic(source, destination, *, expected_sha256=None):
    destination = Path(destination)
    destination.parent.mkdir(parents=True, exist_ok=True)
    require_space(destination, Path(source).stat().st_size)
    with atomic_file(destination) as temporary:
        with Path(source).open("rb") as reading, temporary.open("wb") as writing:
            shutil.copyfileobj(reading, writing, length=4 * 2**20)
        if expected_sha256 is not None and digest(temporary) != expected_sha256:
            raise ValueError("Copied file differs from the expected SHA-256: " + str(source))


def remove_tree(path, *, root):
    """Remove an explicitly owned directory strictly inside its configured root."""
    root = Path(root).absolute()
    path = Path(path).absolute()

    if path == root or not path.is_relative_to(root) or path.resolve() != path or root.resolve() != root:
        raise ValueError("Cleanup target is not a contained owned directory: " + str(path))

    for ancestor in (path, *path.parents):
        if ancestor.is_symlink() or ancestor.is_junction():
            raise ValueError("Cleanup path contains a link or junction: " + str(ancestor))

    if not path.exists():
        return

    for child in path.rglob("*"):
        if child.is_symlink() or child.is_junction():
            raise ValueError("Cleanup tree contains a link or junction: " + str(child))

    shutil.rmtree(path)
