"""Opt-in checks of source associations, native graph propagation and all scores."""

import csv
import math
from collections import Counter, defaultdict
from functools import lru_cache
from pathlib import Path

from ..measurement import native
from ..measurement.model import NONCLINICAL_ROOTS


def inspect(snapshot, model):
    _source_associations(snapshot)

    for term in snapshot.ontology.parents:
        if set(model.ontology.get_ancestors([term])) != set(model.ancestors[term]):
            raise ValueError("Shared ontology propagation differs from the author's strict ancestors: " + term)

    counts = Counter()

    for terms in snapshot.diseases.values():
        counts.update(model.ontology.transfer(terms))

    information = {term: -math.log2(count / len(snapshot.diseases)) for term, count in counts.items()}
    _equal(information, model.information)
    excluded = {"HP:0000001", *NONCLINICAL_ROOTS}

    for root in NONCLINICAL_ROOTS:
        excluded.update(model.ontology.get_descendants([root]))

    reference = {"information": information, "ancestors": model.ancestors, "excluded": excluded}
    report = {"status": "passed", "ontology_terms_checked": len(model.ancestors),
              "information_content_terms_checked": len(information), "diseases_checked": len(snapshot.diseases),
              "genes_checked": len(snapshot.genes),
              "disease_phenotype_pairs_checked": sum(map(len, snapshot.diseases.values())),
              "disease_gene_pairs_checked": sum(map(len, snapshot.disease_genes.values())),
              "method": "Original source rows, author ontology traversal, independent frequency counts and log2"}

    return report, reference


def scores(patient, candidates, model, reference):
    query, _ = native.phenotypes(patient, model.snapshot)
    information, ancestors, excluded = (reference[key] for key in ("information", "ancestors", "excluded"))
    patient_terms = _filter([term for term in query if term in information], ancestors, excluded, prune=True)

    @lru_cache(maxsize=1000000)
    def similarity(left, right):
        if left == right:
            return 1.0

        denominator = information[left] + information[right]
        common = ancestors[left] & ancestors[right]

        if not denominator or not common:
            return 0.0

        return 2 * max(information[term] for term in common) / denominator

    disease_scores = {}

    try:
        for disease, original in model.snapshot.diseases.items():
            single = _filter(original, ancestors, excluded, prune=True)
            double = _filter(original, ancestors, excluded, prune=False)
            single_sum, single_weight = _weighted(patient_terms, single, information, similarity)
            forward_sum, forward_weight = _weighted(patient_terms, double, information, similarity)
            reverse_sum, reverse_weight = _weighted(double, patient_terms, information, similarity)
            disease_scores[disease] = ((single_sum / single_weight if single_weight else 0.0)
                                       + ((forward_sum + reverse_sum) / (forward_weight + reverse_weight)
                                          if forward_weight + reverse_weight else 0.0))

        expected = {gene: max(disease_scores[disease] for disease in diseases)
                    for gene, diseases in model.gene_diseases.items()}
        actual = {row["id"]: row["score"] for row in candidates}
        _equal(expected, actual)

        return {"status": "passed", "disease_scores_checked": len(disease_scores), "gene_scores_checked": len(expected),
                "max_absolute_error": max(abs(expected[gene] - actual[gene]) for gene in expected),
                "method": "Independent weighted best matches, released filtering policy, integrated disease scores and gene maxima"}

    finally:
        similarity.cache_clear()


def _filter(terms, ancestors, excluded, *, prune):
    redundant = set().union(*(ancestors[term] for term in terms)) if prune else set()

    return [term for term in terms if term not in excluded and term not in redundant]


def _weighted(left, right, information, similarity):
    if not right:
        return 0.0, 0.0

    return (math.fsum(max(similarity(term, other) for other in right) * information[term] for term in left),
            math.fsum(information[term] for term in left))


def _equal(expected, actual):
    if set(expected) != set(actual):
        raise ValueError("Native Phen2Disease identifiers differ from the independent calculation")

    for key in expected:
        if not math.isclose(expected[key], actual[key], rel_tol=1e-12, abs_tol=1e-12):
            raise ValueError("Native Phen2Disease value differs from independent calculation: " + str(key))


def _source_associations(snapshot):
    path = Path(snapshot.provenance["sources"]["genes_to_phenotype.txt"]["path"])
    phenotypes, genes = defaultdict(set), defaultdict(set)

    with path.open(encoding="utf-8-sig", newline="") as stream:
        first = stream.readline().rstrip("\r\n")

        if first.startswith("#Format: "):
            columns = first[len("#Format: "):].split("<tab>")
            gene, term, disease = (columns.index(name) for name in ("entrez-gene-id", "HPO-Term-ID", "disease-ID for link"))

        else:
            columns = first.split("\t")
            gene, term, disease = (columns.index(name) for name in ("ncbi_gene_id", "hpo_id", "disease_id"))

        for row in csv.reader(stream, delimiter="\t"):
            if not row or row[0].startswith("#"):
                continue

            resolved = snapshot.ontology.resolve(row[term])

            if resolved is not None:
                phenotypes[row[disease]].add(resolved)
                genes[row[disease]].add(row[gene])

    if ({key: set(values) for key, values in snapshot.diseases.items()} != dict(phenotypes)
            or {key: set(values) for key, values in snapshot.disease_genes.items()} != dict(genes)):
        raise ValueError("Normalized disease/phenotype/gene identities differ from their original source rows")
