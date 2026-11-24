"""
Unit: original_benchmarks.phen2disease.reference
Layer: Subsystem
Purpose: Acquire author reference inputs and establish stable truth identifiers.
Contract: Require exact profile/link reconstruction from the pinned 2021 export.
          Label resolution is outcome metadata, never a historical knowledge feed.
"""

import zipfile
from collections import defaultdict

from common import files

from . import acquisition
from .models import Resource


def initialize(settings, patients, engine, study):
    # Phase 1: Acquire the complete released reference inputs and supplement.
    directory = settings.directories.system / "reference"
    artifacts = files.read_json(settings.catalogue)["reference"]
    paths = {}

    for name, specification in artifacts.items():
        study.reporter.update("initialization", stage="author reference: " + name)
        paths[name] = str(acquisition.obtain(specification, directory / name))

    # Phase 2: Verify profiles, reciprocal mappings and their dated identifier export.
    identifiers, report = _verify(paths)

    # Phase 3: Freeze the reference handle and compact reconstruction evidence.
    manifest = directory / "manifest.json"
    document = {"paths": paths, "artifacts": artifacts, "identifiers": identifiers, "checks": report,
                "matrix": "regenerated from author equations; original saved matrix unavailable"}
    files.write_json(manifest, document)
    files.write_json(study.directory / "reference.json", document)

    return Resource(directory, manifest)


def _verify(paths):
    profiles = files.read_json(paths["profiles.json"])
    links = files.read_json(paths["disease-genes.json"])
    reverse = files.read_json(paths["gene-diseases.json"])
    pairs = {(disease, gene) for disease, genes in links.items() for gene in genes}

    if pairs != {(disease, gene) for gene, diseases in reverse.items() for disease in diseases}:
        raise ValueError("Released disease/gene mappings are not reciprocal")

    with zipfile.ZipFile(paths["diseaselist.zip"]) as archive:
        original = {name.rsplit("/", 1)[-1]: archive.read(name).decode().splitlines() for name in archive.namelist() if not name.endswith("/")}

    if profiles != original:
        raise ValueError("Released disease lists disagree with the released JSON profiles")

    identifiers, reconstructed, mappings = defaultdict(set), defaultdict(set), defaultdict(set)

    with open(paths["gene-identifiers.tsv"], encoding="utf-8") as stream:
        for line in stream:
            if not line.strip() or line.startswith("#"):
                continue

            fields = line.rstrip("\r\n").split("\t")
            gene, symbol, term, disease = fields[0], fields[1], fields[2], fields[-1]

            if not gene.isdigit() or not term.startswith("HP:"):
                raise ValueError("Invalid released gene identity export")

            identifiers[symbol].add(gene)
            reconstructed[disease].add(term)
            mappings[disease].add(symbol)

    if reconstructed != {key: set(value) for key, value in profiles.items()} or mappings != {key: set(value) for key, value in links.items()}:
        raise ValueError("The dated source export does not exactly reproduce released disease profiles and gene mappings")

    if any(len(identifiers[symbol]) != 1 for _, symbol in pairs):
        raise ValueError("A released candidate gene has an ambiguous numeric identity")

    return {symbol: sorted(values) for symbol, values in identifiers.items()}, {
        "disease_profiles_reproduced": len(profiles), "mapping_pairs_reproduced": len(pairs),
        "gene_symbols_unambiguous": len(identifiers), "input_labels_repaired": False}
