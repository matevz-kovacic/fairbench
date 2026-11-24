"""
Unit: original_benchmarks.lirical.patients
Layer: Subsystem
Purpose: Acquire original public phenopackets and source-date evidence.
Contract: Original cohort entries stay independent of the main experiment. Freeze
          eligibility attributes before scores; retain undated cases in the audit.
"""

from collections import Counter
from pathlib import Path

from common import files

from .. import acquisition
from ..models import Resource
from . import dating, readers


def initialize(settings, study):
    # Phase 1: Acquire and parse the pinned original phenopacket cohort.
    directory = settings.directories.patients
    cases, receipts = _sources(settings, study)

    # Phase 2: Collect study-owned publication evidence through the common date resolvers.
    evidence = dating.acquire(cases, directory / "publication_evidence", study.reporter)

    # Phase 3: Apply explicit earlier-case corrections and identify repeated source rows.
    reviews = files.read_json(Path(__file__).with_name("date_reviews.json"))
    _annotate(cases, reviews)

    # Phase 4: Publish the original cohort and its audit manifest.
    manifest = directory / "manifest.json"
    document = {"cases": cases, "case_count": len(cases), "cohorts": dict(Counter(row["cohort"] for row in cases)),
                "artifacts": receipts, "publication_evidence": evidence, "counts_are_unique_people": False}
    files.write_json(manifest, document)
    files.write_json(study.directory / "patients.json", document)

    return Resource(directory, manifest)


def _sources(settings, study):
    cases, receipts = [], []

    for cohort in files.read_json(settings.catalogue)["cohorts"]:
        study.reporter.update("initialization", stage="original patients: " + cohort["id"])
        path = acquisition.obtain(cohort["artifact"], settings.directories.patients / (cohort["id"] + ".archive"))
        cases.extend(readers.read(path, cohort))
        receipts.append({"cohort": cohort["id"], **cohort["artifact"], "path": str(path)})

    return cases, receipts


def _annotate(cases, reviews):
    if set(reviews) - {case["patient_id"] for case in cases}:
        raise ValueError("Case-date review refers to an absent patient")

    identifiers = Counter((case["cohort"], case.get("original_identifier", case["source_id"])) for case in cases)

    for case in cases:
        review = reviews.get(case["patient_id"])
        case["publication"], case["date_basis"], case["date_exclusion"] = dating.reviewed(case, review)
        case["date_review"] = review
        case["source_identifier_repeated"] = identifiers[case["cohort"], case.get("original_identifier", case["source_id"])] > 1


def select(cases, settings):
    requested = settings.patient_ids

    if settings.dry_run and not requested:
        requested = ("public384/PMID:26358773-Janecke-2015-SLC9A3-Patient_9", "public384/PMID:29146883-Bluteau-2018-SAMD9L-UB085")

    if requested and set(requested) - {case["patient_id"] for case in cases}:
        raise ValueError("Requested patient is absent from the original cohort")

    return [case for case in cases if not requested or case["patient_id"] in requested]
