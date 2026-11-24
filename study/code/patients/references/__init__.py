"""Acquire shared patient references before preparing any measurement inputs."""

import hashlib
import json
from datetime import date
from pathlib import Path

from common import files, parallel_acquisition
from .. import source_files
from . import genome, publications
from .models import PatientReferences


def initialize(study_date, data_directory, sources, settings, download, fetch, reporter=None):
    if date.fromisoformat(settings["gene_identifiers_date"]) > study_date:
        raise ValueError("Gene identifiers were released after the configured study date")

    source = source_files.find(sources, "all_phenopackets.zip")
    configuration = {"study_date": study_date.isoformat(), "source_sha256": source.sha256, "settings": settings}
    signature = hashlib.sha256(json.dumps(configuration, sort_keys=True).encode()).hexdigest()
    directory = Path(data_directory).resolve() / "references" / signature[:20]
    manifest = directory / "manifest.json"

    if manifest.exists():
        record = files.read_json(manifest)

        if record["configuration"] != configuration:
            raise ValueError("Reference freeze conflicts with its configuration")

        for item in [*record["files"].values(), *record["evidence"]]:
            if files.identity(item["path"]) != {key: item[key] for key in ("path", "sha256", "bytes")}:
                raise ValueError("Frozen patient reference changed: " + item["path"])

        return _handle(directory, record)

    _progress(reporter, "gene identifiers and reference genome")
    requests = [(settings["gene_identifiers_url"], directory / "gene-identifiers.tsv", settings["gene_identifiers_sha256"]),
                (settings["reference_url"], directory / "reference.fa.gz", settings["reference_compressed_sha256"])]
    genes, archive = parallel_acquisition.ordered(
        lambda item: download(item[0], item[1], expected_sha256=item[2]), requests)
    fasta, index = genome.prepare(archive, directory / "reference.fa", settings["reference_sha256"], settings["reference_index_sha256"])
    _progress(reporter, "publication dates")
    cache, evidence = publications.acquire(publications.identifiers(source.path), directory, fetch, reporter)
    record = {"schema": 1, "configuration": configuration, "evidence": evidence,
              "files": {name: files.identity(path) for name, path in
                        (("gene_identifiers", genes), ("archive", archive), ("reference", fasta),
                         ("index", index), ("publication_cache", cache))}}
    files.write_json(manifest, record)

    return _handle(directory, record)


def _handle(directory, record):
    held = record["files"]

    return PatientReferences(directory, directory / "manifest.json", Path(held["publication_cache"]["path"]),
                             Path(held["gene_identifiers"]["path"]), Path(held["reference"]["path"]),
                             tuple(record["configuration"]["settings"]["normalizer"]))


def _progress(reporter, stage):
    if reporter is not None:
        reporter.update("initialization", stage=stage)
