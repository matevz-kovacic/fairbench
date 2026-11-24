"""
Unit: patients.sources.acquisition
Layer: Orchestrator
Purpose: Acquire only the files needed from one selected patient-source release.
Contract: Store all source archives in the supplied patient directory. Import
          verified local archives or use the shared atomic HTTP downloader.
          Verify publisher sizes and checksums before returning file identities.
          Never extract, modify or delete a borrowed source archive.
"""

from pathlib import Path

from common import downloads, http, parallel_acquisition
from . import sources, storage


def acquire(source, release, directory, local_sources):
    assets = {asset["name"]: asset for asset in release["files"]}
    acquired = []
    hashes = {}

    if source.get("checksums"):
        checksum_file = _acquire(assets[source["checksums"]], directory, local_sources)
        acquired.append(checksum_file)
        hashes = sources.checksums(Path(checksum_file["path"]))

        if any(name not in hashes for name in source["files"]):
            raise ValueError("Publisher checksum list omits a required patient-source file")

    def obtain(name):
        asset = assets[name]
        expected = hashes.get(name, asset.get("sha256"))
        return _acquire(asset, directory, local_sources, expected)

    # The publisher's checksum list must finish first. Independent payloads can
    # then overlap without changing their identity or the published file order.
    acquired.extend(parallel_acquisition.ordered(obtain, source["files"]))

    return acquired


def _acquire(asset, directory, local_sources, expected_sha256=None):
    destination = directory / asset["name"]

    if not storage.exists(destination):
        borrowed = downloads.borrowed(asset["url"], expected_sha256, local_sources, directory / "evidence")

        if borrowed is not None:
            identity = storage.acquired_file(asset, borrowed, "borrowed", expected_sha256)
            path = downloads.import_file(asset["url"], borrowed, destination, identity["sha256"])

            return storage.acquired_file(asset, path, "owned", expected_sha256)

    path = http.download_file(asset["url"], destination, expected_sha256=expected_sha256)

    return storage.acquired_file(asset, path, "owned", expected_sha256)
