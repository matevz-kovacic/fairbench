"""
Unit: original_benchmarks.phen2gene.patients
Layer: Subsystem
Purpose: Initialize the complete original cohort and explicit date evidence.
Contract: Preserve literal truth and input order. Reuse the shared publication
          dating method while keeping every input and evidence file study-owned.
"""

import hashlib
import re
import zipfile
from pathlib import Path

from common import files, http, locking

from .. import acquisition
from ..models import Resource
from . import dating


def initialize(settings, study):
    directory = settings.directories.patients
    specification = files.read_json(settings.catalogue)["patients"]
    study.reporter.update("initialization", stage="original patients")

    with locking.exclusive(directory / "patients.lock"):
        archive = acquisition.obtain(specification, directory / "testing_data.zip")
        cases, backgrounds, missing = read(archive, specification)
        pmids = sorted({case["pmid"] for case in cases if case["pmid"]})
        dates, evidence = dating.acquire(pmids, directory / "publication_evidence", http.fetch_page, study.reporter)
        reviews = files.read_json(Path(__file__).with_name("date_reviews.json"))

        if set(reviews) - {case["patient_id"] for case in cases}:
            raise ValueError("Case-date review refers to an absent original patient")

        for case in cases:
            case["source_publication"] = dates.get(case["pmid"])
            case["date_review"] = reviews.get(case["patient_id"])

        manifest = directory / "manifest.json"
        files.write_json(manifest, {"cases": cases, "backgrounds": backgrounds,
                                    "truth_without_input": missing, "archive": specification,
                                    "publication_evidence": evidence,
                                    "date_policy": "Earliest print/electronic source-paper date, with documented case-specific corrections and exclusions."})
        files.write_json(study.directory / "patients.json", files.read_json(manifest))

    return Resource(directory, manifest)


def read(path, specification):
    truth, cases, used = {}, [], set()

    with zipfile.ZipFile(path) as archive:
        for line in archive.read(specification["truth_member"]).decode().splitlines():
            group, identifier, gene = line.split("\t")

            if identifier in truth and truth[identifier] != gene.strip():
                raise ValueError("Conflicting original truth: " + identifier)

            truth[identifier] = gene.strip()

        for name in sorted(archive.namelist()):
            parts = name.split("/")

            if len(parts) != 3 or parts[1] not in specification["groups"] or not parts[2]:
                continue

            group, identifier = parts[1:]
            label = "TAF1" + identifier if group == "TAF1" else identifier
            raw = archive.read(name)
            terms = raw.decode().split()

            if label not in truth or any(re.fullmatch(r"HP:\d{7}", term) is None for term in terms):
                raise ValueError("Unresolved truth or invalid original HPO input: " + name)

            used.add(label)
            match = re.search(r"PMID(\d+)", identifier)
            cases.append({"patient_id": group + "/" + identifier, "group": group,
                          "gene_symbol": truth[label], "terms": terms, "input_sha256": hashlib.sha256(raw).hexdigest(),
                          "pmid": match[1] if match else ("26637982" if group == "TAF1" else None)})

        backgrounds = [archive.read("testing_data/random_gene_sets/unirandomselect_" + str(index)).decode().splitlines()
                       for index in range(1, 11)]

    if len(cases) != specification["expected_input_files"] or any(len(set(values)) != 999 for values in backgrounds):
        raise ValueError("Released cohort size or candidate backgrounds changed")

    return cases, backgrounds, [{"identifier": key, "gene_symbol": truth[key]} for key in sorted(truth.keys() - used)]


