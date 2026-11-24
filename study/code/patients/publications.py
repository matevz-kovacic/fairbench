"""Supplement the frozen date cache with PubMed's full publication records.

ESummary sometimes omits an electronic publication date present in EFetch.
Both records can also use an electronic issue date instead of first online
publication. Earlier indexing therefore triggers a publisher-date check even
when PubMed supplies an electronic date.
Indexing history only detects unresolved inconsistencies; it never dates a case.
The transport is supplied by the coordinator and owns verified HTTP reuse.
"""

import csv
import hashlib
import xml.etree.ElementTree as ET
from pathlib import Path

from common import files
from . import doi_dates, publication


def acquire(pmids, cache, directory, fetch, reporter=None):
    with Path(cache).open(encoding="utf-8", newline="") as stream:
        rows = {row["pmid"]: row for row in csv.DictReader(stream, delimiter="\t")}

    evidence = []
    ordered = sorted(pmids, key=int)

    for start in range(0, len(ordered), 100):
        batch = ordered[start:start + 100]
        url = "https://eutils.ncbi.nlm.nih.gov/entrez/eutils/efetch.fcgi?db=pubmed&retmode=xml&id=" + ",".join(batch)
        path = Path(directory) / (hashlib.sha256(url.encode()).hexdigest() + ".xml")
        fetch(url, path)
        documents = parse(path)
        checksum = files.digest(path)

        if set(documents) != set(batch):
            raise ValueError("PubMed EFetch did not return exactly the requested publication records")

        for pmid, document in documents.items():
            row = dict(rows.get(pmid, {"pmid": pmid, "status": "ok"}))
            row["full_record_dates"] = document["dates"]
            row["full_record_electronic_dates"] = document["electronic_dates"]
            row["full_record_index_dates"] = document["index_dates"]
            row["full_record_sha256"] = checksum
            row["same_work_pmids"] = document["same_work_pmids"]

            if document["doi"]:
                row["doi"] = document["doi"]

            if document["chapter"]:
                row["doctype"] = "chapter"

            rows[pmid] = row

        evidence.append({"url": url, **files.identity(path)})

        if reporter is not None:
            reporter.update("initialization", stage="full publication records", completed=start + len(batch), total=len(ordered))

    for index, pmid in enumerate(ordered):
        row = rows[pmid]

        try:
            needs_verification = publication.resolve(row)["requires_verification"]

        except ValueError:
            continue

        if needs_verification:
            if reporter is not None:
                reporter.update("initialization", stage="publication date verification", completed=index, total=len(ordered))

            rows[pmid], additional = doi_dates.supplement(row, Path(directory) / "doi", fetch)

            if additional is not None:
                evidence.append(additional)

    return rows, evidence


def parse(path):
    result = {}

    for document in ET.parse(path).getroot():
        citation = document.find("MedlineCitation")

        if citation is None:
            citation = document.find("BookDocument")

        if citation is None:
            raise ValueError("Unrecognized PubMed full-record document")

        pmid = citation.findtext("PMID")

        if not pmid or pmid in result:
            raise ValueError("Missing or duplicate full-record PMID")

        dates = []
        electronic = []
        journal = citation.find("Article/Journal/JournalIssue/PubDate")

        if journal is not None:
            dates.append(_date(journal))

        for held in citation.findall("Article/ArticleDate"):
            if held.get("DateType") == "Electronic":
                dates.append(_date(held))
                electronic.append(_date(held))

        history = document.findall("PubmedData/History/PubMedPubDate")
        indices = []

        for held in history:
            match held.get("PubStatus"):
                case "epublish" | "ppublish" | "aheadofprint":
                    dates.append(_date(held))

                    if held.get("PubStatus") != "ppublish":
                        electronic.append(_date(held))

                case "entrez" | "pubmed":
                    indices.append(_date(held))

        doi = document.findtext("PubmedData/ArticleIdList/ArticleId[@IdType='doi']")

        if not doi:
            doi = citation.findtext("Article/ELocationID[@EIdType='doi']")

        result[pmid] = {"dates": sorted(set(dates)), "index_dates": sorted(set(indices)),
                        "electronic_dates": sorted(set(electronic)),
                        "chapter": document.tag == "PubmedBookArticle", "doi": doi or "",
                        "same_work_pmids": sorted({item.findtext("PMID") for item in citation.findall("CommentsCorrectionsList/CommentsCorrections")
                                                   if item.get("RefType") in ("RepublishedFrom", "RepublishedIn")
                                                   and item.findtext("PMID")})}

    return result


def _date(element):
    if element.findtext("MedlineDate"):
        return element.findtext("MedlineDate")

    year = element.findtext("Year")
    month = element.findtext("Month")
    day = element.findtext("Day")

    if not year or day and not month:
        raise ValueError("Invalid PubMed publication date element")

    if month and month.isdigit():
        return "-".join([year, month.zfill(2)] + ([day.zfill(2)] if day else []))

    return " ".join(value for value in (year, month, day) if value)
