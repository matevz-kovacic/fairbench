"""
Unit: original_benchmarks.exomiser.dataset_intervals
Layer: Subsystem
Purpose: Check public access to historically documented phenotype and hg19 data.
Contract: A HEAD response establishes current accessibility, not original byte
          identity or compatibility. Availability dates are conservative bounds.
"""

from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
import time
import urllib.error
import urllib.request

from common import files

from .models import Resource
from . import network


def initialize(settings, patients, engine, study):
    study.reporter.update("initialization", stage="historical archive accessibility")
    sources = files.read_json(settings.catalogue)["historical"]

    with ThreadPoolExecutor(max_workers=4) as pool:
        rows = list(pool.map(probe, sources))

    directory = settings.directories.system / "dataset_intervals"
    manifest = directory / "manifest.json"
    document = {"components": rows, "probed_utc": datetime.now(timezone.utc).isoformat(),
                "historical_execution_tested": False, "historical_byte_identity_verified": False,
                "availability_dates_are_bounds": True}
    files.write_json(manifest, document)
    files.write_json(study.directory / "datasets.json", document)

    return Resource(directory, manifest)


def probe(specification, *, retry=False, reporter=None):
    recovery = network.Recovery()
    failures = []

    while True:
        errors = []

        if retry and reporter:
            reporter.update("initialization", stage="checking archive source")

        for url in network.urls(specification["url"]):
            request = urllib.request.Request(url, method="HEAD")

            try:
                with urllib.request.urlopen(request, timeout=network.SOCKET_TIMEOUT) as response:
                    headers = {key: ", ".join(response.headers.get_all(key)) for key in response.headers.keys()}

                    return {**specification, "http_status": response.status, "headers": headers,
                            "accessible": response.status == 200, "response_url": url, "probe_errors": failures}

            except (urllib.error.URLError, OSError) as error:
                errors.append(error)
                failures.append({"url": url, "error": str(error), "http_status": getattr(error, "code", None)})

                if url == specification["url"] and not network.retryable(error):
                    break

        if not retry:
            return {**specification, "http_status": getattr(errors[0], "code", None), "accessible": False,
                    "probe_error": str(errors[0]), "probe_errors": failures}

        delay = recovery.delay(errors[0])

        if reporter:
            reporter.update("initialization", stage="archive source | " + network.reason(errors[0])
                            + "; retry in " + str(round(delay)) + "s")

        time.sleep(delay)
