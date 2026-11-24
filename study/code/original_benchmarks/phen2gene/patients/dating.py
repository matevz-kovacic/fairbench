"""
Unit: original_benchmarks.phen2gene.patients.dating
Layer: Adapter
Purpose: Reuse the main study's publication dating and apply case-specific evidence.
Contract: Source-paper dates are not an exhaustive certification of first case
          appearance. Known earlier reports override them; unresolved identities
          remain excluded. All acquired evidence belongs to this benchmark.
"""

from datetime import date

from patients import publication, publications
from patients.references import publications as summaries


def acquire(pmids, directory, fetch, reporter=None):
    ordered = sorted(set(pmids), key=int)
    cache, evidence = summaries.acquire(ordered, directory / "summary", fetch, reporter)
    rows, additional = publications.acquire(ordered, cache, directory / "full", fetch, reporter)
    resolved = {}

    for pmid in ordered:
        try:
            resolved[pmid] = publication.resolve(rows[pmid])

        except ValueError as error:
            resolved[pmid] = {"requires_verification": True, "reason": str(error)}

    return resolved, evidence + additional


def resolve(case):
    source = case.get("source_publication") or {}
    review = case.get("date_review")

    if review:
        _validate_review(case, review)

        match review["status"]:
            case "unresolved_prior_case_identity":
                return None, "unresolved_prior_case_identity", "unresolved_prior_case_identity"

            case "earlier_case_report" | "verified_first_case_report":
                lower = date.fromisoformat(review["lower"])
                upper = date.fromisoformat(review.get("upper", review["lower"]))

                if lower > upper or source.get("lower") and lower.isoformat() > source["lower"]:
                    raise ValueError("Reviewed case date is reversed or later than its source publication")

                resolved = {"date": lower.isoformat() if lower == upper else lower.isoformat() + "/" + upper.isoformat(),
                            "lower": lower.isoformat(), "upper": upper.isoformat(),
                            "precision": "day" if lower == upper else "range", "requires_verification": False,
                            "evidence": review["evidence"]}

                return resolved, review["status"], None

            case _:
                raise ValueError("Unknown case-date review status: " + review["status"])

    if not source.get("lower"):
        return None, "unavailable", source.get("reason") or "no_public_patient_date"

    if source.get("requires_verification"):
        return source, "source_publication_unresolved", "publication_date_requires_verification"

    return {**source, "upper": source.get("upper", source["lower"])}, "source_publication", None


def _validate_review(case, review):
    if not review.get("evidence") or not review.get("reason"):
        raise ValueError("A case-date review requires primary evidence and its reason")

    if review.get("input_sha256") != case.get("input_sha256") or not case.get("input_sha256"):
        raise ValueError("Case-date review does not match the original patient input: " + case["patient_id"])
