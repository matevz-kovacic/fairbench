"""
Unit: original_benchmarks.phen2disease.dataset_normalization
Layer: Subsystem
Purpose: Prepare reference or complete historical model inputs in owned scratch.
Contract: Rebuild derived data from the selected state's ontology and associations.
          All normalized files are removed on success, exception or interruption.
"""

import tempfile
from collections import defaultdict
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path

from common import files

from .. import acquisition
from . import ontology


@dataclass
class Snapshot:
    graph: object
    profiles: dict
    links: dict
    provenance: dict


@contextmanager
def prepared(reference, datasets, state, reporter):
    root = Path(tempfile.gettempdir()) / "fairbench-original-phen2disease"

    with acquisition.workspace(root, "snapshot-") as work:
        label = state["id"] if state else "rebuilt_reference"
        reporter.update("measurements", stage="normalization", snapshot=label)

        if state:
            snapshot = _historical(state, datasets.directory / "downloads", work)

        else:
            snapshot = _reference(files.read_json(reference.manifest), work)

        yield snapshot


def _reference(reference, work):
    paths = reference["paths"]
    graph, report = ontology.read(Path(paths["hp.obo"]).read_bytes(), work / "hp.obo", "2021-04-13")
    profiles = files.read_json(paths["profiles.json"])
    mappings = files.read_json(paths["disease-genes.json"])
    identifiers = reference["identifiers"]

    if any(term not in graph.parents for terms in profiles.values() for term in terms):
        raise ValueError("An author reference profile term is absent from its ontology")

    links = {disease: [identifiers[symbol][0] for symbol in symbols] for disease, symbols in mappings.items()}

    return Snapshot(graph, profiles, links, {"arm": "rebuilt_reference", "ontology": report,
                                           "artifacts": reference["artifacts"], "identity_checks": reference["checks"]})


def _historical(state, cache, work):
    components = state["components"]
    raw = acquisition.historical_inputs(components, cache)

    if any(value > components["ontology"]["date"] for value in ontology.dates(raw["ontology"])):
        raise ValueError("Historical ontology header postdates the planned availability bound")

    graph, report = ontology.read(raw["ontology"], work / "hp.obo", components["ontology"]["date"])
    profiles, excluded = defaultdict(set), defaultdict(int)

    for fields in _rows(raw["profiles"]):
        if len(fields) != 5 or not fields[2].isdigit() or not fields[3].startswith("HP:"):
            raise ValueError("Unexpected historical disease/gene/phenotype row")

        term = graph.resolve(fields[3])

        if term is None:
            excluded[fields[3]] += 1
            continue

        profiles[_disease(fields[0])].add(term)

    links = defaultdict(set)

    for fields in _rows(raw["genes"]):
        if len(fields) == 1 or len(fields) > 1 and not fields[1]:
            continue

        if len(fields) != 3 or not fields[1].isdigit():
            raise ValueError("Unexpected historical disease/gene mapping row")

        links[_disease(fields[0])].add(fields[1])

    if not profiles or not links:
        raise ValueError("Historical state contains no usable disease profiles or gene links")

    return Snapshot(graph, {key: sorted(value) for key, value in sorted(profiles.items())},
                    {key: sorted(value) for key, value in sorted(links.items())},
                    {"arm": "historical", "state": state, "ontology": report, "unresolved_profile_terms": dict(excluded),
                     "mapping_policy": "Complete dated disease-to-gene table; no later symbol aliases or association fallback"})


def _rows(raw):
    for line in raw.decode("utf-8-sig").splitlines():
        if line and not line.startswith("#"):
            yield line.split("\t")


def _disease(value):
    namespace, separator, identifier = value.partition(":")

    if not separator or not identifier:
        raise ValueError("Disease identifier lacks a namespace")

    return ("ORPHA" if namespace == "ORPHANET" else namespace) + ":" + identifier
