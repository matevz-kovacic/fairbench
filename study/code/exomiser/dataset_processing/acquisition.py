"""
Unit: exomiser.dataset_processing.acquisition
Layer: Orchestrator
Purpose: Acquire and extract the two sources attached to one trusted interval.
Contract: Borrow verified prior downloads read-only; otherwise use the shared
          atomic HTTP primitive. Raw archives use a stable acquisition cache;
          extraction belongs to the disposable workspace. Retain pinned partials
          across failed attempts and release archives after their last consumer.
          Preserve receipts in reports. No plan inference.
"""

import hashlib
from pathlib import Path

from common import downloads, http, parallel_acquisition
from ..adapters import files, formats, zipfiles
from . import storage


def acquire(interval, engine, workspace, *, reporter=None):
    # Phase 1: Acquire each explicitly selected component and its native members.
    artifacts = []
    archives = []

    # Fetch independent archives together; extract and record them in the
    # original order. Converter/scoring code and native members are unchanged.
    parallel_acquisition.ordered(lambda component: _archive(component, engine, workspace),
                                 (interval["genome"], interval["phenotype"]))

    for component in (interval["genome"], interval["phenotype"]):
        acquired, receipt = _component(component, engine, workspace, reporter=reporter)
        artifacts.extend(acquired)
        archives.append(receipt)

    # Phase 2: Preserve source identities outside the disposable dataset directory.
    result = {"interval": interval, "artifacts": artifacts, "archives": archives}
    files.write_json(workspace["reports"] / "acquisition.json", result)

    return result


def _component(component, engine, workspace, *, reporter=None):
    # Phase 1: Acquire the source; a hash disagreement never falls through to a mirror.
    label = component["release"] + "_" + component["component"]
    storage.record_phase(workspace, "archive acquisition: " + label, reporter)
    archive, url, borrowed = _archive(component, engine, workspace)

    # Phase 2: Extract only the release's own native consumers and identify formats.
    storage.record_phase(workspace, "archive extraction: " + label, reporter)
    destination = workspace["work"] / "original" / label
    selected = zipfiles.native_members(archive)
    # Borrowed bytes were checked by _archive; owned downloads carry verification receipts.
    checksum = engine["local_sources"][url]["sha256"] if borrowed else None

    def progress(member, completed, total):
        if reporter is not None:
            stage = f"extracting {Path(member).name}: {completed / 2**30:.2f}/{total / 2**30:.2f} GiB"
            reporter.update("measurements", stage=stage, snapshot=workspace["interval_id"])

    record = zipfiles.extract(archive, destination, selected, archive_sha256=checksum, progress=progress)
    artifacts = formats.describe(destination, record, component)
    receipt = {"component": label, "url": url, "path": str(archive), "borrowed": borrowed,
               "sha256": record["archive_sha256"], "members": record["files"]}

    return artifacts, receipt


def _archive(component, engine, workspace):
    expected = component.get("sha256") or None
    local = engine.get("local_sources", {})

    for url in component["download_urls"]:
        held = downloads.borrowed(url, expected, local, workspace["reports"])

        if held is not None:
            return held, url, True

    # The initialized plan orders its usable sources; the HTTP adapter owns retries.
    url = component["download_urls"][0]
    destination = workspace["downloads"] / _key(url) / (component["release"] + "_" + component["component"] + ".zip")
    pin = expected or local.get(url, {}).get("sha256")
    archive = http.download_file(url, destination, expected_sha256=pin)
    receipt = files.read_json(archive.with_name(archive.name + ".download.json"))
    files.write_json(workspace["reports"] / (archive.name + ".download.json"), receipt)

    return archive, url, False


def release_unused(directory, intervals):
    """Own archive cleanup; retain only resources with a pending consumer."""
    directory = Path(directory).resolve()

    if not directory.exists():
        return

    retained = {_key(url) for interval in intervals for field in ("genome", "phenotype")
                for url in interval[field]["download_urls"]}

    for path in directory.iterdir():
        if path.name not in retained:
            files.remove_tree(path, root=directory)


def _key(url):
    return hashlib.sha256(url.encode()).hexdigest()
