"""Acquire shared evidence using a preserved snapshot for the mutable GenCC URL."""

import gzip
import shutil
from pathlib import Path

from common import files
from patients.novelty import evidence


def acquire(settings, directory, *, study_date=None, download=None):
    gencc = settings.get("gencc", {})

    def obtain(url, destination, *, expected_sha256):
        archive = gencc.get("archive")

        if url != gencc.get("url") or archive is None:
            return download(url, destination, expected_sha256=expected_sha256)

        return _restore(archive, destination, expected_sha256)

    return evidence.acquire(settings, directory, study_date=study_date, download=obtain)


def _restore(archive, destination, expected):
    destination = Path(destination)

    if destination.exists():
        if files.digest(destination) != expected:
            raise ValueError("Published GenCC snapshot changed")

        return destination

    actual = files.identity(archive["path"])

    if any(actual[key] != archive[key] for key in ("sha256", "bytes")):
        raise ValueError("Bundled GenCC snapshot changed")

    with files.atomic_file(destination) as temporary:
        with gzip.open(archive["path"], "rb") as source, temporary.open("wb") as output:
            shutil.copyfileobj(source, output, length=1024 * 1024)

        if files.digest(temporary) != expected:
            raise ValueError("Uncompressed GenCC snapshot differs from its pin")

    return destination
