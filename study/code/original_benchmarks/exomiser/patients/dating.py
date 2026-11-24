"""
Unit: original_benchmarks.exomiser.patients.dating
Layer: Adapter
Purpose: Resolve original source publications using the common metadata policy.
Contract: Reuse date code, never main-study patient data. Resolving a cited PMID
          is not evidence that this was the individual's first case report.
"""

from common import http
from patients import publication, publications
from patients.references import publications as summaries


def acquire(cases, directory, reporter):
    pmids = sorted({pmid for case in cases for pmid in case["pmids"] if pmid.isascii() and pmid.isdigit()}, key=int)
    cache, evidence = summaries.acquire(pmids, directory / "summary", http.fetch_page, reporter)
    records, additional = publications.acquire(pmids, cache, directory / "full", http.fetch_page, reporter)
    dates = {}

    for pmid, record in records.items():
        try:
            dates[pmid] = publication.resolve(record)

        except ValueError as error:
            dates[pmid] = {"requires_verification": True, "reason": str(error)}

    return dates, records, evidence + additional
