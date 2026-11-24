"""Verified, resumable acquisitions owned by the receiving subsystem."""

import hashlib
from pathlib import Path

from common import files, http


def obtain(resource, directory):
    key = hashlib.sha256(resource["url"].encode()).hexdigest()
    directory = Path(directory) / key
    name = resource.get("name", resource["url"].rsplit("/", 1)[-1])

    if not isinstance(name, str) or name in ("", ".", "..") or Path(name).name != name or "\\" in name or ":" in name:
        raise ValueError("Resource filename is not a basename")

    return http.download_file(resource["url"], directory / name, expected_sha256=resource.get("sha256"),
                              expected_md5=resource.get("md5"), expected_bytes=resource.get("bytes"))


def release_unused(directory, resources):
    """Release complete resource directories after their final scheduled consumer."""
    directory = Path(directory).resolve()
    retained = {hashlib.sha256(item["url"].encode()).hexdigest() for item in resources}

    if not directory.exists():
        return

    for path in directory.iterdir():
        if path.name not in retained:
            files.remove_tree(path, root=directory)
