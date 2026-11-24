"""
Unit: original_benchmarks.phen2gene.acquisition
Layer: Adapter
Purpose: Acquire pinned artifacts and extract regular archive members safely.
Contract: Shared HTTP owns atomic transfers and checksum failures. This module
          owns extraction workspaces and removes them on every exit.
"""

import os
import shutil
import tarfile
import tempfile
import zipfile
from contextlib import contextmanager
from pathlib import Path, PurePosixPath

from common import downloads, files, http


def obtain(specification, destination):
    destination = Path(destination)
    index = os.environ.get("FAIRBENCH_ARTIFACT_CACHE")

    if index and not destination.exists():
        sources = files.read_json(index)
        source = sources.get(specification["url"])

        if source:
            downloads.import_file(specification["url"], source, destination, specification["sha256"])

    return http.download_file(specification["url"], destination,
                              expected_sha256=specification["sha256"], expected_bytes=specification["bytes"])


@contextmanager
def consumed(specification, destination):
    """Own a state-specific download only until its required input has been read."""
    destination = Path(destination)
    failure = None

    try:
        yield obtain(specification, destination)

    except BaseException as error:
        failure = error
        raise

    finally:
        files.delete_files([destination], failure=failure)


@contextmanager
def workspace(directory, prefix):
    directory = Path(directory).resolve()
    directory.mkdir(parents=True, exist_ok=True)
    work = Path(tempfile.mkdtemp(prefix=prefix, dir=directory))
    failure = None

    try:
        yield work

    except BaseException as error:
        failure = error
        raise

    finally:
        try:
            files.remove_tree(work, root=directory)

        except OSError as error:
            if failure is None:
                raise

            failure.add_note("Workspace cleanup failed: " + str(error))


def extract_zip(path, directory, select=lambda name: name):
    seen = set()

    with zipfile.ZipFile(path) as archive:
        for member in archive.infolist():
            if member.is_dir():
                continue

            relative = select(member.filename)

            if relative is None:
                continue

            target = _target(directory, relative)

            if target in seen or (member.external_attr >> 16) & 0o170000 == 0o120000:
                raise ValueError("Duplicate or linked archive member: " + member.filename)

            seen.add(target)
            target.parent.mkdir(parents=True, exist_ok=True)

            with archive.open(member) as source, target.open("wb") as destination:
                shutil.copyfileobj(source, destination)


def extract_perl(path, directory):
    with tarfile.open(path) as archive:
        for member in archive:
            parts = PurePosixPath(member.name).parts

            if len(parts) < 3 or parts[1] != "lib" or member.isdir():
                continue

            if not member.isfile():
                raise ValueError("Nonregular Perl library member: " + member.name)

            target = _target(directory, "/".join(parts[2:]))
            target.parent.mkdir(parents=True, exist_ok=True)

            with archive.extractfile(member) as source, target.open("wb") as destination:
                shutil.copyfileobj(source, destination)


def without_root(name):
    return name.split("/", 1)[1] if "/" in name else None


def _target(directory, name):
    relative = PurePosixPath(name)

    if relative.is_absolute() or any(part in ("..", ".") for part in relative.parts) or "\\" in name or ":" in name:
        raise ValueError("Unsafe archive member: " + name)

    target = Path(directory).joinpath(*relative.parts).resolve()

    if not target.is_relative_to(Path(directory).resolve()) or target == Path(directory).resolve():
        raise ValueError("Archive member escaped extraction directory")

    return target
