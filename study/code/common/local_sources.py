"""
Unit: common.local_sources
Layer: Adapter
Purpose: Read optional frozen pins for previously acquired local archives.
Contract: A local path is a candidate, not verification. Acquisition must hash
          it before use. Never import the old framework or alter its manifest.
          Missing optional manifests simply provide no local candidates.
"""

from pathlib import Path

import yaml


def catalogue(data_directory):
    data_root = Path(data_directory).parent
    manifest = data_root.parent / "configs" / "manifest.yaml"

    return read_catalogue(manifest, data_root / "raw")


def read_catalogue(manifest, raw_directory):
    manifest = Path(manifest)
    raw_directory = Path(raw_directory).resolve()

    if not manifest.is_file():
        return {}

    content = yaml.safe_load(manifest.read_text(encoding="utf-8"))
    result = {}

    for entry in content["entries"]:
        checksum = entry.get("sha256")

        if not checksum:
            continue

        path = (raw_directory / entry["path"]).resolve()

        if not path.is_relative_to(raw_directory):
            raise ValueError("Local cache path escapes data/raw")

        result[entry["url"]] = {"path": str(path), "sha256": checksum, "bytes": entry.get("size")}

    return result
