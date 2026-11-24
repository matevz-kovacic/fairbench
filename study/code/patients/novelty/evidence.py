"""Dated positive reports and reviewed first discoveries, never database absence."""

import csv
from collections import defaultdict
from datetime import date
from pathlib import Path
from urllib.parse import urlsplit

from common import files
from .. import publication
from . import curations


def acquire(settings, directory, *, study_date=None, download=None):
    """Give shared evidence a stable location independent of a system's code freeze."""
    acquired = {}

    for name, identity in sorted(settings.items()):
        if name == "gencc":
            if study_date is None or date.fromisoformat(identity["available_at"]) > study_date:
                raise ValueError("GenCC evidence snapshot is after the study date")

            destination = Path(directory) / identity["sha256"] / "gencc.tsv"
            download(identity["url"], destination, expected_sha256=identity["sha256"])
            acquired[name] = files.identity(destination)
            continue

        source = Path(identity["path"])
        destination = Path(directory) / identity["sha256"] / (name + source.suffix)

        if files.identity(source) != identity:
            raise ValueError("Configured novelty evidence changed: " + name)

        if destination.exists():
            if files.digest(destination) != identity["sha256"]:
                raise ValueError("Shared novelty evidence changed: " + name)

        else:
            files.copy_atomic(source, destination, expected_sha256=identity["sha256"])

        acquired[name] = files.identity(destination)

    return acquired


def load(settings):
    records = []

    for name, identity in sorted(settings.items()):
        path = Path(identity["path"])

        if files.identity(path) != identity:
            raise ValueError("Novelty evidence changed: " + name)

        match name:
            case "gene_audit":
                records.extend(_gene_audit(path, identity["sha256"]))

            case "reviewed_discoveries":
                for row in files.read_json(path):
                    records.append(_reviewed(row, identity["sha256"]))

            case "reviewed_reports":
                for row in files.read_json(path):
                    records.append({**_reviewed(row, identity["sha256"]), "first_report": False})

            case "gencc":
                records.extend(curations.read(path, identity["sha256"]))

            case _:
                raise ValueError("Unsupported novelty evidence source: " + name)

    return records


def index(patients, reviewed):
    result = defaultdict(list)
    seen = set()

    for record in reviewed:
        result[tuple(record["subject"])].append(record)

        # A reviewed pair establishes the gene and disease, without claiming
        # that either was first discovered in this association's paper.
        match record["subject"]:
            case ["association", gene, disease] if record["source"] != "gencc_assertion":
                for subject in (["gene", gene], ["disease", disease]):
                    result[tuple(subject)].append({**record, "subject": subject, "first_report": False,
                                                   "derived_from_subject": record["subject"]})

    for patient in sorted(patients, key=lambda row: row["patient_id"]):
        published = patient.get("publication")
        gene = patient.get("truth")

        if not published or published.get("requires_verification") or not gene:
            continue

        for subject in [["gene", gene["hgnc_id"]], *[
                subject for disease in patient["diseases"]
                for subject in (["disease", disease["id"]], ["association", gene["hgnc_id"], disease["id"]])]]:
            key = (*subject, published["pmid"])

            if key in seen:
                continue

            seen.add(key)
            record = {"subject": subject, "first_report": False, "date": published["date"],
                      "usable": False, "dating_issue": "retrospective_patient_annotation_requires_review",
                      "lower": published["lower"], "upper": published["upper"], "pmid": published["pmid"],
                      "doi": published.get("doi", ""), "same_work_pmids": published.get("same_work_pmids", []),
                      "source": "published_patient", "patient_id": patient["patient_id"],
                      "source_sha256": patient["source_sha256"]}
            result[tuple(subject)].append(record)

    return result


def _gene_audit(path, checksum):
    with path.open(encoding="utf-8", newline="") as stream:
        for row in csv.DictReader(stream, delimiter="\t"):
            match row["verdict"]:
                case "corrected":
                    label, pmid = row["corrected_date"], row["corrected_pmid"]

                case "confirmed":
                    label, pmid = row["discovery_date"], row["pmid"]

                case "unresolved":
                    continue

                case _:
                    raise ValueError("Unsupported gene discovery audit verdict")

            yield _reviewed({"subject": ["gene", row["hgnc_id"]], "date": label, "pmid": pmid,
                             "reviewer": row["reviewer"], "reason": row["reason_text"], "verdict": row["verdict"],
                             "source": "existing_gene_discovery_audit"}, checksum, require_reason=False)


def _reviewed(row, checksum, *, require_reason=True):
    subject = row.get("subject", [])

    match subject:
        case ["gene", gene] if gene.startswith("HGNC:"):
            pass

        case ["association", gene, disease] if gene.startswith("HGNC:") and ":" in disease:
            pass

        case ["disease", disease] if ":" in disease:
            pass

        case _:
            raise ValueError("Invalid reviewed discovery subject")

    extent = publication.bounds(row.get("date", ""))

    if (not extent or not row.get("reviewer")
            or require_reason and not row.get("reason")):
        raise ValueError("Reviewed discoveries require a date, reviewer and rationale")

    if row.get("pmid"):
        if not str(row["pmid"]).isdigit() or row.get("external_publication"):
            raise ValueError("Reviewed PubMed discoveries require a numeric PMID without an external date override")

    else:
        validate_external_publication(row.get("external_publication"))

    lower, upper = extent

    return {"source": "reviewed_discovery", **row, "pmid": row.get("pmid", ""),
            "first_report": True, "lower": lower.isoformat(), "upper": upper.isoformat(),
            "source_sha256": checksum}


def validate_external_publication(record):
    if not isinstance(record, dict):
        raise ValueError("Reviewed discoveries without a PMID require an external publication")

    required = ("url", "title", "type", "locator", "date_basis", "sha256")

    if any(not isinstance(record.get(key), str) or not record[key].strip() for key in required):
        raise ValueError("External publications require a citation, date basis and source checksum")

    url = urlsplit(record["url"])
    checksum = record["sha256"]

    if (url.scheme != "https" or not url.netloc or len(checksum) != 64
            or any(character not in "0123456789abcdef" for character in checksum)):
        raise ValueError("External publications require an HTTPS source and SHA-256 checksum")
