"""
Unit: original_benchmarks.exomiser.acquisition
Layer: Adapter
Purpose: Acquire pinned originals and publish complete verified ZIP extractions.
Contract: Common HTTP owns resumable transfers and verification stamps. This
          module owns extraction scratch and removes it on every exit.
"""

import hashlib
import os
import stat
import tempfile
import zipfile
from contextlib import contextmanager
from pathlib import Path, PurePosixPath

from common import downloads, files, http

from . import transfers


def obtain(specification, destination, reporter=None):
    destination = Path(destination)
    mapping = os.environ.get("FAIRBENCH_ARTIFACT_CACHE")

    if mapping and not destination.exists():
        source = files.read_json(mapping).get(specification["url"])

        if source:
            downloads.import_file(specification["url"], source, destination, specification["sha256"])

    if specification["bytes"] >= 2**30:
        return transfers.obtain(specification, destination, reporter)

    return http.download_file(specification["url"], destination, expected_sha256=specification["sha256"],
                              expected_md5=specification.get("md5"), expected_bytes=specification["bytes"])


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


def unpack(path, directory, specification, reporter):
    directory = Path(directory).resolve()
    marker = directory / "extraction.json"

    if marker.exists():
        receipt = files.read_json(marker)

        if receipt["archive_sha256"] != specification["sha256"]:
            raise ValueError("Extraction belongs to another source archive")

        if all((directory / row["name"]).is_file() and (directory / row["name"]).stat().st_size == row["bytes"]
               for row in receipt["members"]):
            return receipt

    files.remove_tree(directory, root=directory.parent)

    with workspace(directory.parent, "extract-") as work:
        contents = work / "contents"
        contents.mkdir()

        with zipfile.ZipFile(path) as archive:
            entries = [entry for entry in archive.infolist() if not entry.is_dir()]
            names = [_member_name(entry) for entry in entries]

            if len(set(names)) != len(names):
                raise ValueError("Archive contains duplicate file names")

            files.require_space(contents, sum(entry.file_size for entry in entries))
            pins = _pins(archive, entries)
            members = []

            for entry, name in zip(entries, names):
                reporter.update("initialization", stage="extract original database: " + name)
                destination = contents / name
                destination.parent.mkdir(parents=True, exist_ok=True)
                checksum = hashlib.sha256()

                with archive.open(entry) as source, destination.open("wb") as output:
                    while block := source.read(4 * 2**20):
                        checksum.update(block)
                        output.write(block)

                expected = pins.get(name)

                if expected and checksum.hexdigest() != expected:
                    raise ValueError("Published archive-member SHA256 differs: " + name)

                members.append({"name": name, "sha256": checksum.hexdigest(), "bytes": entry.file_size,
                                "crc32": entry.CRC, "published_sha256_verified": expected is not None})

        if set(pins) - set(names):
            raise ValueError("Published checksum manifest names missing archive members")

        receipt = {"archive_sha256": specification["sha256"], "all_member_crc32_checked": True, "members": members}
        files.write_json(contents / "extraction.json", receipt)
        contents.rename(directory)

    return receipt


def _member_name(entry):
    name = PurePosixPath(entry.filename)

    if name.is_absolute() or ".." in name.parts or "\\" in entry.filename or ":" in entry.filename or stat.S_ISLNK(entry.external_attr >> 16):
        raise ValueError("Unsafe archive member: " + entry.filename)

    return name.as_posix()


def _pins(archive, entries):
    pins = {}

    for entry in entries:
        if not entry.filename.endswith(".sha256"):
            continue

        for line in archive.read(entry).decode("utf-8").splitlines():
            if not line.strip():
                continue

            digest, name = line.split(maxsplit=1)
            name = name.lstrip("*")

            if name in pins and pins[name] != digest:
                raise ValueError("Conflicting archive member checksums")

            pins[name] = digest

    return pins
