"""
Unit: original_benchmarks.lirical.acquisition
Layer: Adapter
Purpose: Acquire pinned inputs and own decompression and verification workspaces.
Contract: Publish only verified bytes; remove scratch data on every exit. A Git
          object pin is checked before importing into the durable download cache.
"""

import gzip
import hashlib
import os
import tempfile
import zipfile
from contextlib import contextmanager
from pathlib import Path

from common import downloads, files, http, parallel_acquisition


def obtain(specification, destination):
    destination = Path(destination)

    if specification.get("sha256"):
        return _sha256(specification, destination)

    receipt = destination.with_name(destination.name + ".source.json")

    if destination.exists() and receipt.exists():
        identity = files.read_json(receipt)

        if identity["git_blob_sha1"] != specification["git_blob_sha1"] or identity["url"] != specification["url"]:
            raise ValueError("Cached historical artifact has a different source identity")

        return _sha256({**specification, "sha256": identity["sha256"]}, destination)

    with workspace(destination.parent, "verify-") as work:
        path = http.download_file(specification["url"], work / "artifact", expected_bytes=specification["bytes"])
        checksum = hashlib.sha1(("blob " + str(path.stat().st_size) + "\0").encode())

        with path.open("rb") as stream:
            for block in iter(lambda: stream.read(1024 * 1024), b""):
                checksum.update(block)

        if checksum.hexdigest() != specification["git_blob_sha1"]:
            raise ValueError("Downloaded historical artifact differs from its pinned Git object")

        identity = {"url": specification["url"], "git_blob_sha1": checksum.hexdigest(), "sha256": files.digest(path)}

        if destination.exists():
            files.delete_files([destination])

        downloads.import_file(specification["url"], path, destination, identity["sha256"])
        files.write_json(receipt, identity)

    return destination


def _sha256(specification, destination):
    mapping = os.environ.get("FAIRBENCH_ARTIFACT_CACHE")

    if mapping and not destination.exists():
        source = files.read_json(mapping).get(specification["url"])

        if source:
            downloads.import_file(specification["url"], source, destination, specification["sha256"])

    return http.download_file(specification["url"], destination, expected_sha256=specification["sha256"], expected_bytes=specification["bytes"])


def historical(specification, directory):
    name = hashlib.sha256(specification["url"].encode()).hexdigest()
    path = obtain(specification, Path(directory) / name)

    if specification.get("member"):
        with zipfile.ZipFile(path) as archive:
            return archive.read(specification["member"])

    return gzip.decompress(path.read_bytes())


def historical_inputs(specifications, directory):
    """Read required members, then release compressed payloads owned by this cache."""
    directory = Path(directory).resolve()
    paths = {directory / hashlib.sha256(item["url"].encode()).hexdigest() for item in specifications.values()}
    failure = None

    try:
        # Several requested members can share one archive. Deduplicate BEFORE
        # parallel acquisition, then retain original ordered member extraction.
        unique = {item["url"]: item for item in specifications.values()}
        parallel_acquisition.ordered(
            lambda item: obtain(item, directory / hashlib.sha256(item["url"].encode()).hexdigest()), unique.values())
        # Multiple required members of one archive share the verified download.
        return {kind: historical(item, directory) for kind, item in specifications.items()}

    except BaseException as error:
        failure = error
        raise

    finally:
        files.delete_files(paths, failure=failure)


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
