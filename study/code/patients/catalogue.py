"""Prepare a shared catalogue from verified archives and explicitly supplied references."""

import csv
import hashlib
import json
import zipfile
from collections import Counter
from pathlib import Path

from common import files
from . import diagnosis, novelty, phenotypes, publication, publications, sex, source_files, variants, temporal_policy
from .models import PatientCatalogue, UnsupportedPatient
from .references.publications import identifiers
from .novelty import dating


def prepare(sources, references, fetch, reporter=None, *, novelty_settings=None):
    dependencies = _dependencies(sources, references)
    dependencies["novelty_evidence"] = novelty_settings or {}
    pmids = identifiers(dependencies["phenopackets"]["path"])
    publication_rows, evidence = publications.acquire(pmids, references.publication_cache, sources.directory / "publication_evidence", fetch, reporter)
    reviewed = novelty.evidence.load(dependencies["novelty_evidence"])
    additional_pmids = {row["pmid"] for row in reviewed if row["pmid"]} - set(pmids)

    if additional_pmids:
        additional, held = publications.acquire(additional_pmids, references.publication_cache,
                                               sources.directory / "publication_evidence", fetch, reporter)
        publication_rows.update({pmid: additional[pmid] for pmid in additional_pmids})
        evidence.extend(held)

    reviewed = dating.resolve(reviewed, publication_rows)
    dependencies["publication_evidence"] = evidence
    signature = hashlib.sha256(json.dumps(dependencies, sort_keys=True).encode()).hexdigest()
    directory = sources.directory / "prepared" / signature[:20]
    manifest = directory / "manifest.json"
    catalogue = directory / "patients.jsonl"

    if manifest.exists():
        saved = files.read_json(manifest)

        if saved["dependencies"] != dependencies or files.digest(catalogue) != saved["catalogue"]["sha256"]:
            raise ValueError("Prepared patient catalogue changed")

        if files.identity(directory / "novelty.csv") != saved["novelty_report"]:
            raise ValueError("Patient novelty report changed")

        return _handle(directory, dependencies, references)

    genes = _table(references.gene_identifiers, "hgnc_id")
    seen = set()
    rows = []

    with zipfile.ZipFile(dependencies["phenopackets"]["path"]) as archive:
        for member in sorted(archive.namelist()):
            if not member.endswith(".json"):
                continue

            payload = archive.read(member)
            row = _patient(json.loads(payload), publication_rows, genes)

            if row["patient_id"] in seen:
                raise ValueError("Duplicate phenopacket ID: " + row["patient_id"])

            seen.add(row["patient_id"])
            row["source_member"] = member
            row["source_sha256"] = hashlib.sha256(payload).hexdigest()
            rows.append(row)

    novelty.annotate(rows, reviewed)
    rows = temporal_policy.apply(rows)

    with files.atomic_file(catalogue) as temporary, temporary.open("w", encoding="utf-8", newline="\n") as output:
        for row in rows:
            output.write(json.dumps(row, sort_keys=True) + "\n")

    report = _novelty_report(directory, rows)
    counts = Counter(row["exclusion"] or "ready" for row in rows)
    strata = Counter(row["novelty"]["stratum"] for row in rows)

    files.write_json(manifest, {"schema": 4, "phenotype_policy": phenotypes.POLICY, "dependencies": dependencies,
                               "catalogue": files.identity(catalogue), "counts": dict(counts),
                               "novelty_counts": dict(strata), "novelty_report": files.identity(report),
                               "novelty_basis_counts": dict(Counter(row["novelty"]["basis"] for row in rows)),
                               "novelty_rule": ("Status fixed at case publication from dated curated assertions and reviewed human reports. "
                                                "Where that evidence is insufficient, first observed gene and association publications in the "
                                                "complete dated cohort supply an explicitly labelled proxy. Reviewed discoveries and date corrections "
                                                "take precedence. Ambiguous ordering and curated conflicts remain unresolved. Disease discovery "
                                                "status is not inferred from the cohort. First observed never asserts first scientific discovery."),
                               "publication_rule": "Earliest print/electronic publication; full uncertainty bounds; book chapters excluded.",
                               "input_rule": ("Explicit GRCh38 causal small variants; one causal gene; "
                                              "deterministic certified background; no genotype repair.")})

    return _handle(directory, dependencies, references)


def read(handle):
    with handle.patients.open(encoding="utf-8") as stream:
        return [json.loads(line) for line in stream]


def _patient(packet, publications, genes):
    identifier = packet.get("id")

    if not isinstance(identifier, str) or not identifier.strip():
        raise ValueError("Patient source has no stable identifier")

    row = {"patient_id": identifier, "assembly": "hg38", "sex": packet.get("subject", {}).get("sex", "UNKNOWN_SEX"),
           "publication": None, "truth": None, "variants": [], "hpo_ids": [], "excluded_hpo_ids": [], "exclusion": "",
           "diseases": novelty.diseases(packet)}
    pmids = {item.get("id", "")[5:] for item in packet.get("metaData", {}).get("externalReferences", [])
             if item.get("id", "").startswith("PMID:") and item["id"][5:].isdigit()}

    try:
        if len(pmids) != 1:
            raise UnsupportedPatient("requires_one_publication_pmid")

        row["publication"] = publication.resolve(publications.get(next(iter(pmids))))
        row["truth"] = diagnosis.truth(packet, genes)
        row["variants"], _ = variants.causal_variants(packet)
        row["hpo_ids"], row["excluded_hpo_ids"] = phenotypes.extract(packet)

        if not row["hpo_ids"] or any(not value.startswith("HP:") or not value[3:].isdigit() for value in row["hpo_ids"]):
            raise UnsupportedPatient("missing_or_invalid_observed_phenotypes")

        sex.exomiser(row["sex"])

    except ValueError as error:
        row["exclusion"] = str(error)

    return row


def _dependencies(sources, references):
    dependencies = {"source_manifest": files.identity(sources.manifest), "study_date": sources.study_date.isoformat(),
                    "implementation": {path.relative_to(Path(__file__).parent).as_posix(): files.digest(path)
                                       for path in sorted(Path(__file__).parent.rglob("*.py"))
                                       if not path.name.startswith("test_")},
                    "normalizer": list(references.normalizer), "references": files.identity(references.manifest)}

    for key, path in (("pubmed_cache", references.publication_cache), ("gene_identifiers", references.gene_identifiers),
                      ("reference", references.reference), ("reference_index", Path(str(references.reference) + ".fai"))):
        dependencies[key] = files.identity(path)

    archives = (("phenopackets", "all_phenopackets.zip"),
                ("backgrounds_repository", "repository_snapshot.tar.gz"),
                ("backgrounds_vcfs", "vcfs.tar"))

    for name, filename in archives:
        item = source_files.find(sources, filename)
        dependencies[name] = {"path": str(item.path.resolve()), "sha256": item.sha256, "bytes": item.bytes}

    return dependencies


def _novelty_report(directory, patients):
    path = directory / "novelty.csv"
    columns = ("patient_id", "publication_date", "hgnc_id", "disease_ids", "stratum", "gene_status",
               "association_status", "disease_status", "reason", "evidence_id", "basis")

    with files.atomic_file(path) as temporary, temporary.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=columns)
        writer.writeheader()

        for patient in patients:
            record = {key: patient["novelty"][key] for key in columns[4:]}
            record.update(patient_id=patient["patient_id"], publication_date=(patient["publication"] or {}).get("date", ""),
                          hgnc_id=(patient["truth"] or {}).get("hgnc_id", ""),
                          disease_ids=";".join(item["id"] for item in patient["diseases"]))
            writer.writerow(record)

    return path


def _table(path, key):
    with Path(path).open(encoding="utf-8", newline="") as stream:
        rows = list(csv.DictReader(stream, delimiter="\t"))

    result = {row[key]: row for row in rows}

    if len(result) != len(rows):
        raise ValueError("Duplicate identifiers in " + str(path))

    return result


def _handle(directory, dependencies, references):
    return PatientCatalogue(directory, directory / "manifest.json", directory / "patients.jsonl",
                            Path(dependencies["backgrounds_repository"]["path"]),
                            Path(dependencies["backgrounds_vcfs"]["path"]),
                            references.reference, references.normalizer)
