"""
Unit: original_benchmarks.lirical.patients.dating
Layer: Adapter
Purpose: Resolve original-case dates using the main study's metadata policy.
Contract: Reuse date code only, never prepared patient data. Publisher and PubMed
          evidence remain study-owned; source dates are not first-case guarantees.
"""

import hashlib
from urllib.parse import urlencode

from common import files, http
from patients import doi_dates, publication, publications
from patients.references import publications as summaries


def acquire(cases, directory, reporter):
    # Phase 1: Resolve DOI-only literature references to their exact public PMIDs.
    identifiers = _doi_identifiers(sorted({case["doi"] for case in cases if case["doi"]}), directory / "identifiers", reporter)

    for case in cases:
        if case["doi"] and not case["pmid"]:
            case["pmid"] = identifiers.get(case["doi"])

    # Phase 2: Apply the same summary, full-record and publisher-date checks as the main experiment.
    pmids = sorted({case["pmid"] for case in cases if case["pmid"]}, key=int)
    cache, evidence = summaries.acquire(pmids, directory / "summary", http.fetch_page, reporter)
    records, additional = publications.acquire(pmids, cache, directory / "full", http.fetch_page, reporter)
    dated = {pmid: _resolve(record) for pmid, record in records.items()}

    # Phase 3: Resolve remaining DOI-only records without inventing publication dates.
    for doi in sorted({case["doi"] for case in cases if case["doi"] and not case["pmid"]}):
        row, receipt = doi_dates.supplement({"doi": doi, "pmid": None, "status": "ok"}, directory / "doi", http.fetch_page)
        dated[doi] = _resolve(row)

        if receipt:
            additional.append(receipt)

    for case in cases:
        case["source_publication"] = dated.get(case["pmid"] or case["doi"])

    return evidence + additional


def _doi_identifiers(dois, directory, reporter):
    result = {}

    for start in range(0, len(dois), 20):
        batch = dois[start:start + 20]
        query = " OR ".join('DOI:"' + doi + '"' for doi in batch)
        url = "https://www.ebi.ac.uk/europepmc/webservices/rest/search?" + urlencode({"query": query, "format": "json", "resultType": "core", "pageSize": 1000})
        path = http.fetch_page(url, directory / (hashlib.sha256(url.encode()).hexdigest() + ".json"))
        document = files.read_json(path)
        entries = document.get("resultList", {}).get("result", [])

        if int(document.get("hitCount", 0)) > len(entries):
            raise ValueError("DOI identity lookup was truncated")

        for doi in batch:
            matches = {row["id"] for row in entries if row.get("source") == "MED" and row.get("doi", "").lower() == doi}

            if len(matches) == 1:
                result[doi] = next(iter(matches))

        reporter.update("initialization", stage="original DOI identities", completed=min(start + 20, len(dois)), total=len(dois))

    return result


def _resolve(row):
    try:
        return publication.resolve(row)

    except ValueError as error:
        return {"requires_verification": True, "reason": str(error)}


def reviewed(case, review):
    source = case.get("source_publication") or {}

    if review:
        if review["input_sha256"] != case["input_sha256"] or not review.get("reason") or not review.get("evidence"):
            raise ValueError("Case review is not bound to its original patient input")

        match review["status"]:
            case "unresolved_prior_case_identity":
                return None, review["status"], review["status"]

            case "earlier_case_report":
                lower, upper = publication.bounds(review["lower"])[0], publication.bounds(review.get("upper", review["lower"]))[1]

                if lower > upper or source.get("lower") and lower.isoformat() > source["lower"]:
                    raise ValueError("Reviewed case date is reversed or later than its cited report")

                return {**source, "lower": lower.isoformat(), "upper": upper.isoformat(), "requires_verification": False,
                        "review_evidence": review["evidence"]}, review["status"], None

            case _:
                raise ValueError("Unsupported case-date review")

    if not source.get("lower"):
        return None, "unavailable", "no_resolved_individual_publication_date"

    if source.get("requires_verification"):
        return source, "source_publication_unresolved", "publication_metadata_requires_verification"

    return source, "source_publication", None
