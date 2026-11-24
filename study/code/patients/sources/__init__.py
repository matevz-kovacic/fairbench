"""
Unit: patients.sources
Layer: Orchestrator
Purpose: Initialize date-selected, reproducible patient source acquisition.
Contract: The parent supplies the study date, storage directory, providers and
          optional local cache. Return an explicit source handle. Do not discover
          sibling subsystems or construct measurement VCFs in this stage.
"""

from pathlib import Path

from common import http, parallel_acquisition
from . import acquisition, selection, sources, storage
from .models import PatientSources


def initialize(study_date, data_directory, providers, local_sources) -> PatientSources:
    data_directory = Path(data_directory).resolve()
    directory = data_directory / study_date.isoformat()
    frozen = storage.load(directory, study_date, providers)

    if frozen is not None:
        return frozen

    def obtain(source):
        records, snapshots = _catalogue(source, directory)
        required = source["files"] + ([source["checksums"]] if source.get("checksums") else [])
        release = selection.select(records, study_date, required)
        if source.get('expected_version') and release['version'] != source['expected_version']:
            raise ValueError('Patient release differs from the study specification: '+source['name'])
        archive_directory = data_directory / "archives" / source["name"] / release["id"]
        acquired = acquisition.acquire(source, release, archive_directory, local_sources)
        return {**release, "name": source["name"], "files": acquired}, snapshots

    # Providers are independent and own different archive directories. The
    # common downloader still imposes global and per-host limits across them.
    finished = parallel_acquisition.ordered(obtain, providers)
    releases = [record for record, _ in finished]
    evidence = [item for _, records in finished for item in records]

    return storage.publish(directory, study_date, providers, releases, evidence)


def _catalogue(source, directory):
    url = sources.catalogue_url(source)
    visited = set()
    records = []
    evidence = []

    while url is not None:
        if url in visited or len(visited) >= 100:
            raise ValueError("Patient-source catalogue repeated a page or exceeded 100 pages")

        visited.add(url)
        path = http.fetch_page(url, storage.snapshot_path(directory, url))
        evidence.append(storage.evidence(path, url))
        page, url = sources.read_page(path, source)
        records.extend(page)

    sources.check_catalogue(records, source)

    return records, evidence
