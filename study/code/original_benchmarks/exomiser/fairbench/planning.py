"""Freeze eligibility and a complete prepublication state before observing ranks."""

from collections import Counter
from datetime import date

from ..planning import screen


def build(baseline, catalogue, settings):
    selected = settings.patient_ids or (catalogue["dry_run_patients"] if settings.dry_run else None)
    cases = {case["patient_id"]: case for case in baseline["cases"]}

    if selected and set(selected) - cases.keys():
        raise ValueError("Patient selection is absent from the original cohort")

    # The catalogue need not carry a live probe; never override an explicit access decision.
    components = [{"accessible": True, **row} for row in catalogue["historical"]]
    jobs, decisions = [], []

    for case in baseline["cases"]:
        identifier = case["patient_id"]

        if selected and identifier not in selected:
            continue

        decision = screen(case, components)
        reason = _exclude(case, decision, baseline["comparisons"].get(identifier), settings.study_date)
        decision.update(exclusion=reason, included=not reason, historical_pair_eligible=not reason,
                        cutoff_basis="verified_cited_publication_with_prior_report_screen",
                        first_case_publication_verified=case.get("first_case_publication_verified", False))
        decisions.append(decision)

        if reason:
            continue

        state = _state(decision, components)
        jobs.append({"patient": case, "state": state, "original": baseline["comparisons"][identifier],
                     "publication_lower": decision["publication_lower"], "publication_upper": decision["publication_upper"]})

    return {"jobs": jobs, "decisions": decisions, "selected_cases": len(decisions),
            "original_case_files": len(cases), "eligible_cases": len(jobs),
            "exclusions": dict(Counter(row["exclusion"] for row in decisions if row["exclusion"])),
            "dry_run": settings.dry_run,
            "date_policy": "Components must be available strictly before both endpoints of the cited publication interval; known prior reports and review/reanalysis flags are excluded.",
            "date_limitation": "Cited-publication dates are checked. An exhaustive first-appearance search for every individual is not claimed.",
            "selection_policy": "All-gene reproduction must match. Eligibility never depends on the causal gene's rank or historical presence."}


def _exclude(case, decision, original, cutoff):
    if original is None:
        return "original_case_not_replayed"

    if not original["all_gene_scores_and_ranks_match"]:
        return "original_reproduction_discrepancy"

    if decision["metadata_status"] != "source_date_supported":
        return decision["metadata_status"]

    if decision["prior_case_review_flag"]:
        return "prior_case_identity_requires_review"

    if date.fromisoformat(decision["publication_upper"]) > cutoff:
        return "publication_outside_study_cutoff"

    if not case["genes"]:
        return "causal_gene_missing"

    return ""


def _state(decision, components):
    selected = {}

    for key, kind in (("genome", "hg19"), ("phenotype", "phenotype")):
        release = decision[kind + "_release"]
        matches = [row for row in components if row["component"] == kind and row["release"] == release]

        if len(matches) != 1:
            raise ValueError("Historical component is not unique")

        row = matches[0]

        if row["available_by"] >= decision["publication_lower"]:
            raise ValueError("Historical component violates the strict publication cutoff")

        selected[key] = {**row, "download_urls": [row["url"]]}

    identifier = "hg19_" + selected["genome"]["release"] + "_phenotype_" + selected["phenotype"]["release"]

    return {"id": identifier, "assembly": "hg19", **selected}
