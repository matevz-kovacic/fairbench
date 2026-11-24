"""Normalize dated ontology and disease/gene associations; own the resulting files."""

from common import files, verification
from common.hpo import ontology
from ..models import Snapshot
from . import associations


OUTPUTS = ("disease-phenotypes.json", "disease-genes.json", "gene-symbols.json")


def normalize(interval, acquired, directory):
    directory.mkdir(parents=True, exist_ok=True)
    graph = ontology.read(acquired["hp.obo"])

    if graph.version != "hp/releases/" + interval["release"].removeprefix("v"):
        raise ValueError("Ontology version does not match its release tag")

    with acquired["hp.obo"].open(encoding="utf-8") as stream:
        if any(line.startswith("relationship: part_of ") for line in stream):
            raise ValueError("Phen2Disease ontology contains part_of edges requiring explicit normalization support")

    diseases, disease_genes, genes, report = associations.read(acquired["genes_to_phenotype.txt"], graph)
    failure = None

    try:
        for name, value in zip(OUTPUTS, (diseases, disease_genes, genes)):
            files.write_json(directory / name, value)

        provenance = {"dataset_id": interval["id"], "release": interval["release"],
                      "sources": {name: verification.identity(path) for name, path in acquired.items()},
                      "outputs": {name: files.identity(directory / name) for name in OUTPUTS},
                      "ontology": {"version": graph.version, "active_terms": len(graph.parents),
                                   "edges": sum(map(len, graph.parents.values())), "aliases": len(graph.aliases),
                                   "additional_roots": sorted(term for term, parents in graph.parents.items()
                                                              if not parents and term != "HP:0000001"),
                                   "ignored_self_aliases": graph.self_aliases, "ignored_self_edges": graph.self_edges,
                                   "ambiguous_redirects": graph.ambiguous},
                      "annotations": report, "identifier_namespace": "NCBI Gene / Entrez",
                      "policy": "Disease phenotypes and gene links are the union of positive rows from this release; no later mappings or bundled 2021 data."}

        return Snapshot(directory, graph, diseases, disease_genes, genes, provenance)

    except BaseException as error:
        failure = error
        raise

    finally:
        if failure is not None:
            files.delete_files((directory / name for name in OUTPUTS), failure=failure)


def release(snapshot):
    files.delete_files((snapshot.directory / name for name in OUTPUTS))
