"""Build a cohort-specific date cache from frozen NCBI ESummary responses."""

import csv
import hashlib
import json
import time
import zipfile
from pathlib import Path

from common import files


COLUMNS = ("pmid", "status", "pubdate", "epubdate", "doi", "booktitle", "doctype")


def identifiers(archive):
    pmids = set()

    with zipfile.ZipFile(archive) as source:
        for name in source.namelist():
            if not name.endswith(".json"):
                continue

            packet = json.loads(source.read(name))
            pmids.update(item["id"][5:] for item in packet.get("metaData", {}).get("externalReferences", [])
                         if item.get("id", "").startswith("PMID:") and item["id"][5:].isascii()
                         and item["id"][5:].isdigit())

    return sorted(pmids, key=int)


def acquire(pmids, directory, fetch, reporter=None):
    rows, evidence = [], []

    for start in range(0, len(pmids), 100):
        batch = pmids[start:start + 100]
        url = "https://eutils.ncbi.nlm.nih.gov/entrez/eutils/esummary.fcgi?db=pubmed&retmode=json&id=" + ",".join(batch)
        path = Path(directory) / "evidence" / (hashlib.sha256(url.encode()).hexdigest() + ".json")
        cached = path.exists()

        try:
            fetch(url, path)

        finally:
            if not cached:
                time.sleep(.35)

        rows.extend(parse(files.read_json(path), batch))
        evidence.append({"url": url, **files.identity(path)})

        if reporter is not None:
            reporter.update("initialization", stage="publication dates", completed=start + len(batch), total=len(pmids))

    destination = Path(directory) / "publication-dates.tsv"

    with files.atomic_file(destination) as temporary:
        with temporary.open("w", encoding="utf-8", newline="") as stream:
            writer = csv.DictWriter(stream, fieldnames=COLUMNS, delimiter="\t", lineterminator="\n")
            writer.writeheader()
            writer.writerows(rows)

    return destination, evidence


def parse(document, requested):
    result = document.get("result")

    if not isinstance(result, dict) or document.get("error") or set(result.get("uids", [])) != set(requested):
        raise ValueError("PubMed ESummary did not identify exactly the requested records")

    rows = []

    for pmid in requested:
        item = result.get(pmid)

        if not isinstance(item, dict):
            raise ValueError("PubMed ESummary omitted a requested record")

        if item.get("error"):
            rows.append({"pmid": pmid, "status": "missing"})
            continue

        if str(item.get("uid")) != pmid:
            raise ValueError("PubMed ESummary record identity disagrees with its key")

        identifiers = {value["idtype"]: value["value"] for value in item.get("articleids", [])}
        rows.append({"pmid": pmid, "status": "ok", "pubdate": item.get("pubdate", ""),
                     "epubdate": item.get("epubdate", ""), "doi": identifiers.get("doi", ""),
                     "booktitle": item.get("booktitle", ""), "doctype": item.get("doctype", "")})

    return rows
