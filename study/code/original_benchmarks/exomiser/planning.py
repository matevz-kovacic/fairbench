"""
Unit: original_benchmarks.exomiser.planning
Layer: Core
Purpose: Freeze original replay selection and conservative source-date screening.
Contract: Coverage is provisional, never permission to call a case uncontaminated.
          Known re-reports stay in original reproduction but are flagged here.
"""

from datetime import date

from common import files

from . import patients
from .models import Resource


def initialize(settings, cohort, engine, reference, datasets, study):
    catalogue = files.read_json(settings.catalogue)
    cases = files.read_json(cohort.manifest)["cases"]
    components = files.read_json(datasets.manifest)["components"]
    selected = patients.select(cases, settings, catalogue)
    coverage = [screen(case, components) for case in cases]
    directory = settings.directories.system / "plan"
    manifest = directory / "manifest.json"
    document = {"replay_patients": [case["patient_id"] for case in selected], "coverage": coverage,
                "selection": "explicit_file_stems" if settings.patient_ids else "fixed_two_cases" if settings.dry_run else "all_original_cases",
                "historical_execution": "pending_conversion_and_first_case_verification",
                "date_policy": "strictly_before_both_source_publication_bounds", "dry_run": settings.dry_run}
    files.write_json(manifest, document)
    files.write_json(study.directory / "plan.json", document)

    return Resource(directory, manifest)


def screen(case, components):
    source = case["source_publication"]
    lower, upper = source.get("lower", ""), source.get("upper", "")
    date_problem = _publication_status(lower, upper)
    earlier = {kind: preceding(components, kind, lower) if not date_problem else {} for kind in ("phenotype", "hg19")}
    later = {kind: preceding(components, kind, upper) if not date_problem else {} for kind in ("phenotype", "hg19")}
    review = case.get("review") or {}
    status = date_problem or _coverage_status(source, review, earlier, later)
    title = " | ".join(row.get("description", "") for row in case["references"])

    return {"patient_id": case["patient_id"], "pmids": ";".join(case["pmids"]), "publication_lower": lower,
            "publication_upper": upper, "metadata_status": status,
            "phenotype_release": earlier["phenotype"].get("release"), "hg19_release": earlier["hg19"].get("release"),
            "phenotype_available_by": earlier["phenotype"].get("available_by"), "hg19_available_by": earlier["hg19"].get("available_by"),
            "prior_case_review_flag": bool(review) or any(word in title.lower() for word in ("review", "reanalysis", "re-analysis", "follow-up", "follow up")),
            "source_title": title, "first_case_publication_verified": False,
            "historical_pair_eligible": False, "input_sha256": case["input_sha256"]}


def _coverage_status(source, review, earlier, later):
    if source.get("requires_verification"):
        return "source_date_needs_verification"

    if review.get("status") in ("known_report_before_available_archives", "repeated_source_individual"):
        return review["status"]

    if not all(earlier.values()):
        return "no_demonstrably_accessible_prepublication_snapshot"

    if any(earlier[kind].get("release") != later[kind].get("release") for kind in earlier):
        return "date_range_crosses_snapshot_availability"

    return "source_date_supported"


def _publication_status(lower, upper):
    if lower in (None, "") or upper in (None, ""):
        return "source_date_unresolved"

    if not isinstance(lower, str) or not isinstance(upper, str):
        return "publication_date_invalid"

    try:
        start, end = date.fromisoformat(lower), date.fromisoformat(upper)

    except ValueError:
        return "publication_date_invalid"

    # Snapshot comparison uses canonical YYYY-MM-DD strings, not ISO week/basic forms.
    if start.isoformat() != lower or end.isoformat() != upper:
        return "publication_date_invalid"

    if start > end:
        return "publication_interval_inverted"

    return ""


def preceding(components, kind, before):
    candidates = [row for row in components if row["component"] == kind and row["accessible"]
                  and row["available_by"] and row["available_by"] < before]

    return max(candidates, key=lambda row: row["release"]) if candidates else {}
