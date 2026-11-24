"""Opt-in software checks using independent set propagation and information sums."""

import math
import csv
from collections import defaultdict
from graphlib import TopologicalSorter
from pathlib import Path


def inspect(snapshot, model):
    _source_pairs(snapshot, model)
    graph = snapshot.ontology.parents
    ancestors = {}

    for term in TopologicalSorter(graph).static_order():
        ancestors[term] = {term}.union(*(ancestors[parent] for parent in graph[term]))

    native_edges = {(child, parent) for child, parents in model._child_to_parent.items() for parent in parents}
    expected_edges = {(child, parent) for child, parents in graph.items() for parent in parents}

    if native_edges != expected_edges:
        raise ValueError("Native HPO edge orientation or identity differs from the source ontology")

    gene_terms, by_term = {}, defaultdict(set)

    for gene, terms in model._gene_pheno_map.items():
        gene_terms[gene] = set().union(*(ancestors[term] for term in terms))

        for term in gene_terms[gene]:
            by_term[term].add(gene)

    count = len(gene_terms)
    ic = {term: -math.log2(len(genes) / count) for term, genes in by_term.items()}
    marginal = {}

    for term in by_term:
        parent_genes = set().union(*(by_term[parent] for parent in graph[term]))
        marginal[term] = ic[term] + (math.log2(len(parent_genes) / count) if parent_genes else 0)

    _equal(ic, model._IC)
    _equal(marginal, model._marginal_IC)
    pairs = sum(len(set(terms)) for terms in model._gene_pheno_map.values())

    if pairs != snapshot.provenance["annotations"]["unique_pairs"]:
        raise ValueError("Native annotation pair count differs from normalized source")

    report = {"status": "passed", "edges_checked": len(expected_edges), "genes_checked": count,
              "annotation_pairs_checked": pairs, "information_content_terms_checked": len(ic),
              "method": "Independent topological set propagation and log2 information content"}

    return report, {"ancestors": ancestors, "gene_terms": gene_terms, "marginal": marginal}


def _source_pairs(snapshot, model):
    """Re-read original columns independently and compare every loaded pair."""
    path = Path(snapshot.provenance["sources"]["genes_to_phenotype.txt"]["path"])
    expected = set()

    with path.open(encoding="utf-8-sig", newline="") as stream:
        first = stream.readline().rstrip("\r\n")

        if first.startswith("#Format: "):
            header = first[len("#Format: "):].split("<tab>")
            gene_column, term_column = header.index("entrez-gene-id"), header.index("HPO-Term-ID")

        else:
            header = first.split("\t")
            gene_column, term_column = header.index("ncbi_gene_id"), header.index("hpo_id")

        for row in csv.reader(stream, delimiter="\t"):
            if not row or row[0].startswith("#"):
                continue

            term = snapshot.ontology.resolve(row[term_column])

            if term is not None:
                expected.add((row[gene_column], term))

    actual = {(gene, term) for gene, terms in model._gene_pheno_map.items() for term in terms}

    if actual != expected:
        raise ValueError("Native gene/phenotype associations differ from the original release")


def scores(query, candidates, reference):
    patient_terms = set().union(*(reference["ancestors"].get(term, {term}) for term in query))
    expected = {gene: math.fsum(reference["marginal"].get(term, 0) for term in patient_terms & terms)
                for gene, terms in reference["gene_terms"].items()}
    actual = {row["id"]: row["score"] for row in candidates}
    _equal(expected, actual)

    return {"status": "passed", "candidate_scores_checked": len(expected),
            "max_absolute_error": max(abs(expected[gene] - actual[gene]) for gene in expected),
            "method": "Independent propagated phenotype intersections and math.fsum"}


def _equal(expected, actual):
    if set(expected) != set(actual):
        raise ValueError("Native inspection keys differ from independent reference")

    for key in expected:
        if not math.isclose(expected[key], actual[key], rel_tol=1e-12, abs_tol=1e-12):
            raise ValueError("Native Phrank value differs from independent calculation: " + str(key))
