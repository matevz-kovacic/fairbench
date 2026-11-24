"""
Unit: original_benchmarks.phen2disease.planning
Layer: Subsystem
Purpose: Freeze original-case identity, date, stratum and snapshot eligibility.
Contract: No rank-dependent exclusions. Novelty proxies use the complete dated
          original cohort, never the measured candidate set or main-study inputs.
"""

from collections import defaultdict
from datetime import date

from common import files
from original_benchmarks import temporal

from . import dataset_intervals, patients as patient_sources
from .models import Resource


def initialize(settings, patients, engine, reference, datasets, study):
    # Phase 1: Resolve outcome gene identifiers without changing literal source labels.
    cases = files.read_json(patients.manifest)["cases"]
    identities = files.read_json(reference.manifest)["identifiers"]
    _identities(cases, identities)

    # Phase 2: Annotate source-cohort novelty proxies independently of measurements.
    _strata(cases)

    # Phase 3: Select cases and freeze every inclusion decision before scoring.
    selected = patient_sources.select(cases, settings)
    catalogue = files.read_json(datasets.manifest)["components"]
    jobs = [plan(case, catalogue, settings.study_date) for case in selected]
    document = {"jobs": jobs, "dry_run": settings.dry_run, "original_input_count": len(cases),
                "selected_count": len(jobs), "eligible_pairs": sum(not job["exclusion"] for job in jobs),
                "selection": "All selected original entries; eligibility frozen before any scores"}
    manifest = settings.directories.system / "plan" / "manifest.json"
    files.write_json(manifest, document)
    files.write_json(study.directory / "plan.json", document)

    return Resource(manifest.parent, manifest)


def plan(case, catalogue, study_date):
    published = case["publication"] or {}
    exclusion = case["date_exclusion"] or temporal.publication_issue(published)

    if not case["terms"]:
        exclusion = "empty_original_phenotype_input"

    elif case["source_identifier_repeated"]:
        exclusion = "conflicting_repeated_source_identifier"

    elif case["gene_identity_issue"]:
        exclusion = case["gene_identity_issue"]

    job = {"patient": case, "exclusion": exclusion, "state": None, "component_age_days": None}

    if exclusion:
        return job

    if published["upper"] > study_date.isoformat():
        job["exclusion"] = "publication_after_study_date_or_uncertain"

        return job

    first = dataset_intervals.select(catalogue, published["lower"])
    last = dataset_intervals.select(catalogue, published["upper"])

    if first is None:
        job["exclusion"] = "no_complete_prepublication_state"

    elif last["id"] != first["id"]:
        job["exclusion"] = "publication_range_spans_snapshot_boundary"

    else:
        job["state"] = first
        job["component_age_days"] = {kind: (date.fromisoformat(published["lower"]) - date.fromisoformat(_age_date(item))).days
                                     for kind, item in first["components"].items()}

    return job


def _age_date(item):
    if item.get("header_dates"):
        return max(item["header_dates"])

    if "month end" in item["date_basis"]:
        return item["date"][:8] + "01"

    return item["date"]


def _identities(cases, identifiers):
    for case in cases:
        values = identifiers.get(case["gene_symbol"], [])
        case["gene_identity_issue"] = None

        if case["gene_id"]:
            if values and values != [case["gene_id"]]:
                case["gene_identity_issue"] = "source_gene_identifier_conflicts_with_reference"

        elif len(values) == 1:
            case["gene_id"] = values[0]

        else:
            case["gene_identity_issue"] = "literal_truth_gene_identity_unresolved"


def _strata(cases):
    observations = defaultdict(list)

    for case in cases:
        if case["date_exclusion"] or case["gene_identity_issue"] or temporal.publication_issue(case["publication"]):
            continue

        observations[case["gene_id"]].append(case)

    for case in cases:
        case["stratum"], case["stratum_basis"] = "unresolved", "unresolved"

        if case["date_exclusion"] or case["gene_identity_issue"] or temporal.publication_issue(case["publication"]):
            continue

        gene = _status(case, observations[case["gene_id"]])
        association = _status(case, [row for row in observations[case["gene_id"]] if row["disease_id"] == case["disease_id"]]) if case["disease_id"] else "unresolved"

        match gene, association:
            case "new", _:
                case["stratum"] = "new_disease_gene"

            case "known", "new":
                case["stratum"] = "new_association_in_known_gene"

            case "known", "known":
                case["stratum"] = "established_association"

        if case["stratum"] != "unresolved":
            case["stratum_basis"] = "first_observed_in_original_cohorts_proxy"


def _status(case, observations):
    own = case["publication"]
    key = case["pmid"] or case["doi"]

    # A reviewed earlier appearance can share the later article's source PMID.
    if any(row["publication"]["upper"] < own["lower"] for row in observations):
        return "known"

    earlier_versions = [row for row in observations if (row["pmid"] or row["doi"]) == key
                        and row["publication"]["lower"] < own["lower"]]
    others = [row["publication"] for row in observations if (row["pmid"] or row["doi"]) != key]

    if earlier_versions:
        return "unresolved"

    if any(row["lower"] <= own["upper"] and row["upper"] >= own["lower"] for row in others):
        return "unresolved"

    return "new"
