"""Convert a complete dated release to the unchanged author's two input formats."""

from common import files, verification
from ..models import Snapshot
from common.hpo import ontology
from . import annotations


def normalize(interval, acquired, directory):
    directory.mkdir(parents=True, exist_ok=True)
    graph = ontology.read(acquired["hp.obo"])

    if graph.version != "hp/releases/" + interval["release"].removeprefix("v"):
        raise ValueError("Ontology version does not match its release tag")

    pairs, genes, annotation_report = annotations.read(acquired["genes_to_phenotype.txt"], graph)
    dag = directory / "child-parent.tsv"
    associations = directory / "phenotype-gene.tsv"
    failure = None

    try:
        with files.atomic_file(dag) as temporary, temporary.open("w", encoding="utf-8", newline="\n") as output:
            for child, parents in sorted(graph.parents.items()):
                for parent in parents:
                    output.write(child + "\t" + parent + "\n")

        with files.atomic_file(associations) as temporary, temporary.open("w", encoding="utf-8", newline="\n") as output:
            for term, gene in sorted(pairs):
                output.write(term + "\t" + gene + "\n")

        provenance = {"dataset_id": interval["id"], "release": interval["release"],
                      "sources": {name: verification.identity(path) for name, path in acquired.items()},
                      "outputs": {"dag": files.identity(dag), "annotations": files.identity(associations)},
                      "ontology": {"version": graph.version, "active_terms": len(graph.parents),
                                   "edges": sum(map(len, graph.parents.values())), "aliases": len(graph.aliases),
                                   "additional_roots": sorted(term for term, parents in graph.parents.items()
                                                              if not parents and term != "HP:0000001"),
                                   "ignored_self_aliases": graph.self_aliases, "ignored_self_edges": graph.self_edges,
                                   "ambiguous_redirects": graph.ambiguous},
                      "annotations": annotation_report, "identifier_namespace": "NCBI Gene / Entrez",
                      "policy": "All positive gene annotations supplied by this release; duplicate pairs collapsed. No later mappings."}

        return Snapshot(directory, dag, associations, graph, genes, provenance)

    except BaseException as error:
        failure = error
        raise

    finally:
        if failure is not None:
            files.delete_files((dag, associations), failure=failure)


def release(snapshot):
    """This module owns its normalized files, including consumer failures."""
    files.delete_files((snapshot.dag, snapshot.annotations))
