"""Reuse bounded parallel acquisition when the source publishes an entity checksum."""

import base64
from datetime import datetime, timezone
import hashlib
import re

from common import files, parallel_acquisition

from .. import dataset_intervals, transfers


def acquire(state, directory, evidence, reporter):
    progress = Progress(reporter, state["id"])
    pending = []

    for component in (state["genome"], state["phenotype"]):
        url = component["download_urls"][0]
        name = component["release"] + "_" + component["component"] + ".zip"
        destination = directory / hashlib.sha256(url.encode()).hexdigest() / name
        reused = destination.exists()
        metadata = {**dataset_intervals.probe(component, retry=not reused, reporter=progress),
                    "probed_utc": datetime.now(timezone.utc).isoformat(),
                    "archive_reused": reused, "evidence_scope": "current_server_response"}
        files.write_json(evidence / (name + ".source.json"), metadata)

        if reused:
            # The shared acquisition owner checks its verification receipt on reuse.
            # This fresh probe does not replace the cached payload's acquisition receipt.
            continue

        specification = entity(component, metadata)

        if specification is None:
            # Without a published whole-entity digest, the shared HTTP owner transfers it.
            continue

        # These are an abandoned sequential transfer, not resumable range parts.
        files.delete_files([destination.with_name(name + suffix) for suffix in (".tmp", ".headers.tmp", ".tmp.json", ".tmp.json.tmp")])
        pending.append((specification, destination))

    parallel_acquisition.ordered(lambda item: transfers.obtain(item[0], item[1], progress), pending)


def entity(component, metadata):
    headers = {key.lower(): value for key, value in metadata.get("headers", {}).items()}
    found = re.search(r"(?:^|,\s*)md5=([A-Za-z0-9+/=]+)", headers.get("x-goog-hash", ""))

    if not metadata.get("accessible") or not found or not headers.get("content-length", "").isdigit():
        return None

    digest = base64.b64decode(found[1], validate=True)

    if len(digest) != 16:
        raise ValueError("Source returned an invalid whole-archive MD5")

    return {"url": component["url"], "sha256": component.get("sha256"),
            "md5": digest.hex(), "bytes": int(headers["content-length"])}


class Progress:
    def __init__(self, reporter, snapshot):
        self.reporter = reporter
        self.snapshot = snapshot

    def update(self, phase, **state):
        self.reporter.update("measurements", snapshot=self.snapshot, **state)
