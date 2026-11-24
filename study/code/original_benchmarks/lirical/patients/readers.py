"""
Unit: original_benchmarks.lirical.patients.readers
Layer: Adapter
Purpose: Read the authors' original public phenopackets without changing truth.
Contract: Preserve positive and negative terms, source references and raw hashes.
"""

import hashlib
import json
import re
import zipfile


def read(path, cohort):
    cases = []

    with zipfile.ZipFile(path) as archive:
        for member in sorted(archive.namelist()):
            if not member.endswith(".json"):
                continue

            raw = archive.read(member)
            case = _packet(json.loads(raw), raw)
            case.update(member=member, cohort=cohort["id"], patient_id=cohort["id"] + "/" + case["source_id"])
            cases.append(case)

    if len(cases) != cohort["expected"] or len({row["patient_id"] for row in cases}) != len(cases):
        raise ValueError("Original phenopacket count or unique identity changed")

    return cases


def _packet(packet, raw):
    genes, diseases = packet["genes"], packet["diseases"]
    references = {row["id"][5:] for row in packet["metaData"]["externalReferences"] if row["id"].startswith("PMID:")}

    if len(genes) != 1 or len(diseases) != 1 or len(references) != 1 or not genes[0]["id"].startswith("NCBIGene:"):
        raise ValueError("Ambiguous phenopacket truth or source publication: " + packet["id"])

    positive = [row["type"]["id"] for row in packet["phenotypicFeatures"] if not row.get("negated", False)]
    negative = [row["type"]["id"] for row in packet["phenotypicFeatures"] if row.get("negated", False)]
    diagnosis = diseases[0]["term"]["id"]

    if any(not re.fullmatch(r"HP:\d{7}", term) for term in positive + negative) or not re.fullmatch(r"OMIM:\d+", diagnosis):
        raise ValueError("Invalid original phenotype or disease identifier: " + packet["id"])

    return {"source_id": packet["id"], "gene_symbol": genes[0]["symbol"], "gene_id": genes[0]["id"].split(":")[1],
            "disease_id": diagnosis, "pmid": next(iter(references)), "doi": None,
            "terms": positive, "negative_terms": negative, "contradictory_terms": sorted(set(positive) & set(negative)),
            "input_sha256": hashlib.sha256(raw).hexdigest()}
