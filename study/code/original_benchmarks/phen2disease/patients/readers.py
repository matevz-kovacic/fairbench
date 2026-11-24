"""
Unit: original_benchmarks.phen2disease.patients.readers
Layer: Adapter
Purpose: Read all six published cohort sources without substituting patients.
Contract: Preserve source rows, literal gene labels and HPO order. Distinguish
          repeated source IDs by row; never silently merge conflicting patients.
"""

import csv
import hashlib
import io
import json
import re
import xml.etree.ElementTree as xml
import zipfile


def read(path, cohort):
    match cohort["format"]:
        case "phenopackets":
            cases = _packets(path)

        case "phen2gene":
            cases = _phen2gene(path)

        case "phenoapt":
            cases = _spreadsheet(path, cohort["id"])

        case "yuan":
            cases = _yuan(path)

        case _:
            raise ValueError("Unknown original cohort format")

    if len(cases) != cohort["expected"] or len({row["source_id"] for row in cases}) != len(cases):
        raise ValueError("Original cohort count or row identity changed: " + cohort["id"])

    for case in cases:
        case["patient_id"] = cohort["id"] + "/" + case["source_id"]
        case["cohort"] = cohort["id"]

        if not case["gene_symbol"] or any(re.fullmatch(r"HP:\d{7}", term) is None for term in case["terms"]):
            raise ValueError("Invalid source gene label or HPO identifier: " + case["patient_id"])

    return cases


def _case(identifier, gene, terms, raw, **metadata):
    return {"source_id": identifier, "gene_symbol": gene.strip(), "terms": terms, "negative_terms": [],
            "pmid": None, "doi": None, "gene_id": None, "disease_id": None,
            "input_sha256": hashlib.sha256(raw).hexdigest(), **metadata}


def _packets(path):
    cases = []

    with zipfile.ZipFile(path) as archive:
        for member in sorted(archive.namelist()):
            if not member.endswith(".json"):
                continue

            raw = archive.read(member)
            packet = json.loads(raw)
            genes, diseases = packet["genes"], packet["diseases"]
            references = sorted({row["id"][5:] for row in packet["metaData"]["externalReferences"] if row["id"].startswith("PMID:")})

            if len(genes) != 1 or len(diseases) != 1 or len(references) != 1 or not genes[0]["id"].startswith("NCBIGene:"):
                raise ValueError("Ambiguous phenopacket truth or publication: " + member)

            cases.append(_case(packet["id"], genes[0]["symbol"],
                [row["type"]["id"] for row in packet["phenotypicFeatures"] if not row.get("negated", False)], raw,
                negative_terms=[row["type"]["id"] for row in packet["phenotypicFeatures"] if row.get("negated", False)],
                pmid=references[0], gene_id=genes[0]["id"].split(":")[1], disease_id=diseases[0]["term"]["id"], member=member))

    return cases


def _phen2gene(path):
    cases, truth = [], {}

    with zipfile.ZipFile(path) as archive:
        for line in archive.read("testing_data/probe_info").decode().splitlines():
            group, identifier, gene = line.split("\t")
            truth[identifier] = gene.strip()

        for member in sorted(archive.namelist()):
            parts = member.split("/")

            if len(parts) != 3 or parts[1] not in ("AJHG", "CSH", "TAF1", "DGD", "ColumbiaU") or not parts[2]:
                continue

            group, identifier = parts[1:]
            raw = archive.read(member)
            match = re.search(r"PMID(\d+)", identifier)
            label = "TAF1" + identifier if group == "TAF1" else identifier
            cases.append(_case(group + "/" + identifier, truth[label], raw.decode().split(), raw,
                               pmid=match[1] if match else "26637982" if group == "TAF1" else None, subgroup=group, member=member))

    return cases


def _spreadsheet(path, cohort):
    namespace = {"s": "http://schemas.openxmlformats.org/spreadsheetml/2006/main"}

    with zipfile.ZipFile(path) as archive:
        strings = []

        if "xl/sharedStrings.xml" in archive.namelist():
            strings = ["".join(node.text or "" for node in item.iterfind(".//s:t", namespace))
                       for item in xml.fromstring(archive.read("xl/sharedStrings.xml")).findall("s:si", namespace)]

        rows = xml.fromstring(archive.read("xl/worksheets/sheet1.xml")).findall("s:sheetData/s:row", namespace)
        values = [_cells(row, strings, namespace) for row in rows]

    headers, cases = values[1], []

    for element, values in zip(rows[2:], values[2:]):
        if not values.get("A"):
            continue

        row = {name: values.get(column, "") for column, name in headers.items() if name}
        identifier = row["Cohort_" + str(int(cohort[-1]) - 2) + "_ID"]
        doi = row.get("DOI", "").strip().split("doi.org/")[-1].lower() or None
        number = int(element.attrib["r"])
        raw = json.dumps(row, sort_keys=True).encode()
        cases.append(_case(identifier + "@row" + str(number), row["gene_symbol"], _terms(row["hpo_id"]), raw,
                           doi=doi, source_row=number, original_identifier=identifier, author_subgroup=row.get("subgroup"), source_cells=row))

    return cases


def _cells(row, strings, namespace):
    values = {}

    for cell in row:
        value = cell.findtext("s:v", default="", namespaces=namespace)

        match cell.get("t"):
            case "s":
                value = strings[int(value)]

            case "inlineStr":
                value = "".join(node.text or "" for node in cell.iterfind(".//s:t", namespace))

        values[re.sub(r"\d", "", cell.attrib["r"])] = value

    return values


def _yuan(path):
    with zipfile.ZipFile(path) as archive:
        text = archive.read("SM_Table_1_R1_bbac019.csv").decode("utf-8-sig")

    return [_case(row["Local_ID"], row["Gene"], _terms(row["Phenotype"]), json.dumps(row, sort_keys=True).encode(), source_cells=row)
            for row in csv.DictReader(io.StringIO(text))]


def _terms(value):
    return [term.strip() for term in value.split(";") if term.strip()]
