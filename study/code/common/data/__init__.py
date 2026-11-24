"""Initialize shared study inputs once and pass explicit handles to each system."""

from pathlib import Path
from datetime import date

from common import http, locking
from patients import batch, catalogue, references, sources
from . import configuration, evidence, storage
from .models import CommonData


def initialize(study_date, data_directory, settings=None, *, cached=None, reporter=None):
    directory = Path(data_directory).resolve()
    settings = configuration.read() if settings is None else settings
    expected = storage.request(study_date, settings)

    # Phase 1: Reuse a completed generation without opening writable resources.
    if storage.location(directory, expected).exists():
        return storage.load(directory, study_date, expected)

    # Phase 2: One preparer owns acquisition, backgrounds and patient VCF publication.
    _progress(reporter, "waiting for shared patient inputs")

    with locking.exclusive(directory / "patients" / ".initialization.lock"):
        if storage.location(directory, expected).exists():
            return storage.load(directory, study_date, expected)

        handle = _initialize(study_date, directory, settings, cached, reporter)

        # Phase 3: Publish readiness only after every input has a recorded outcome.
        return storage.publish(handle, expected)


def load(study_date, data_directory, settings=None, *, reporter=None):
    settings = configuration.read() if settings is None else settings
    _progress(reporter, "prepared common data")

    return storage.load(data_directory, study_date, storage.request(study_date, settings))


def _initialize(study_date, directory, settings, cached, reporter):
    _progress(reporter, "patient sources")
    acquired = sources.initialize(study_date, directory / "patients", settings["patient_sources"], cached or {})
    reference = references.initialize(study_date, directory / "patients", acquired,
                                      settings["patient_preparation"], http.download_file, http.fetch_page, reporter)

    _progress(reporter, "patient catalogue")
    novelty = evidence.acquire(settings.get("novelty", {}), directory / "patients" / "evidence",
                               study_date=date.fromisoformat(settings.get('metadata_as_of',study_date.isoformat())),
                               download=http.download_file)
    prepared = catalogue.prepare(acquired, reference, http.fetch_page, reporter, novelty_settings=novelty)
    inputs = batch.prepare(prepared, reporter)

    return CommonData(directory, acquired, reference, prepared, inputs)


def _progress(reporter, stage):
    if reporter is not None:
        reporter.update("initialization", stage=stage)
