"""
Unit: original_benchmarks.exomiser.patients
Layer: Subsystem
Purpose: Acquire only the original PhEval phenotype-only patient inputs.
Contract: File stems identify deposited results. Packet IDs are preserved as
          attributes and must not silently replace the authors' file identities.
"""

import hashlib
import json
import tarfile
from pathlib import Path, PurePosixPath

from common import files

from .. import acquisition
from ..models import Resource
from . import dating


def initialize(settings, study):
    # Phase 1: Acquire the pinned author cohort in this benchmark's own storage.
    catalogue = files.read_json(settings.catalogue)
    study.reporter.update("initialization", stage="original PhEval patients")
    archive = acquisition.obtain(catalogue["corpus"], settings.directories.system / "downloads/corpus.tar.gz")
    directory = settings.directories.patients
    cases = read(archive, catalogue["cohort"], directory / "inputs")

    if len(cases) != catalogue["published"]["total"]:
        raise ValueError("Original phenotype-only cohort count differs from the publication")

    # Phase 2: Resolve cited publications with the common metadata policy.
    dates, records, evidence = dating.acquire(cases, directory / "publications", study.reporter)
    reviews = files.read_json(Path(__file__).with_name("date_reviews.json"))

    if set(reviews) - {case["patient_id"] for case in cases}:
        raise ValueError("Date review refers to an absent original input")

    for case in cases:
        case["source_publication"] = dates.get(case["pmids"][0], {}) if len(case["pmids"]) == 1 else {}
        case["first_case_publication_verified"] = False
        case["review"] = reviews.get(case["patient_id"])

        if case["review"] and case["review"]["input_sha256"] != case["input_sha256"]:
            raise ValueError("Date review does not match the original input bytes")

    # Phase 3: Preserve all cohort records, including undated and repeated cases.
    document = {"cases": cases, "artifact": catalogue["corpus"], "case_count": len(cases),
                "counts_are_unique_people": False, "publication_records": records, "publication_evidence": evidence}
    manifest = directory / "manifest.json"
    files.write_json(manifest, document)
    files.write_json(study.directory / "patients.json", document)

    return Resource(directory, manifest)


def read(path, cohort, directory):
    cases = {}
    directory.mkdir(parents=True, exist_ok=True)
    prefix = "corpora/" + cohort + "/phenopackets/"

    with tarfile.open(path, "r|gz") as archive:
        for entry in archive:
            if not entry.isfile() or not entry.name.startswith(prefix) or not entry.name.endswith(".json"):
                continue

            name = entry.name.removeprefix(prefix)

            if PurePosixPath(name).name != name or "\\" in name or ":" in name:
                raise ValueError("Unsafe original patient file name")

            raw = archive.extractfile(entry).read()
            packet = json.loads(raw)
            identifier = Path(name).stem

            if identifier in cases:
                raise ValueError("Duplicate original patient file: " + identifier)

            with files.atomic_file(directory / name) as temporary:
                temporary.write_bytes(raw)

            references = packet.get("metaData", {}).get("externalReferences", [])
            pmids = sorted({ref["id"].split(":", 1)[1].strip() for ref in references if ref.get("id", "").startswith("PMID:")})
            genes = []

            for interpretation in packet.get("interpretations", []):
                for item in interpretation.get("diagnosis", {}).get("genomicInterpretations", []):
                    gene = item.get("gene") or item.get("variantInterpretation", {}).get("variationDescriptor", {}).get("geneContext")

                    if gene:
                        genes.append(gene)

            cases[identifier] = {"patient_id": identifier, "packet_id": packet.get("id"), "cohort": cohort,
                                 "file_name": name, "source_member": entry.name, "input_sha256": hashlib.sha256(raw).hexdigest(),
                                 "pmids": pmids, "references": references, "genes": genes}

    return [cases[key] for key in sorted(cases)]


def select(cases, settings, catalogue):
    requested = settings.patient_ids or (catalogue["dry_run_patients"] if settings.dry_run else None)

    if requested and set(requested) - {case["patient_id"] for case in cases}:
        raise ValueError("Requested patient file stem is absent from the original cohort")

    return [case for case in cases if not requested or case["patient_id"] in requested]
