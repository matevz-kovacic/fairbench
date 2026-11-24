"""Snapshot-specific information content and native Phen2Disease score kernels."""

import math
from collections import Counter, defaultdict
from functools import lru_cache
from graphlib import TopologicalSorter

from ..engine import kernels


NONCLINICAL_ROOTS = frozenset(("HP:0000005", "HP:0012823", "HP:0032223", "HP:0032443", "HP:0040279"))


class SimilarityRow:
    def __init__(self, term, calculate):
        self.term = term
        self.calculate = calculate

    def __getitem__(self, other):
        return self.calculate(tuple(sorted((self.term, other))))


class Model:
    def __init__(self, snapshot, executable, analysis):
        self.similarity = None
        self.matrix = {}
        self.native = {}
        self.ontology = None

        try:
            self._initialize(snapshot, executable, analysis)

        except BaseException:
            self.close()
            raise

    def _initialize(self, snapshot, executable, analysis):
        self.snapshot = snapshot
        self.ancestors = {}

        for term in TopologicalSorter(snapshot.ontology.parents).static_order():
            self.ancestors[term] = frozenset().union(
                *(self.ancestors[parent] | {parent} for parent in snapshot.ontology.parents[term]))

        counts = Counter()

        for terms in snapshot.diseases.values():
            expanded = set(terms).union(*(self.ancestors[term] for term in terms))
            counts.update(expanded)

        self.information = {term: -math.log2(count / len(snapshot.diseases)) for term, count in sorted(counts.items())}
        self.native = kernels.load(executable, self.ancestors, self.information)
        self.ontology = kernels.ontology(executable, snapshot.ontology.parents)
        self.excluded = {term for term, parents in self.ancestors.items()
                         if term == "HP:0000001" or term in NONCLINICAL_ROOTS or parents & NONCLINICAL_ROOTS}
        self.patient_diseases, self.double_diseases = {}, {}

        for disease, terms in snapshot.diseases.items():
            for mode, target in (("patient", self.patient_diseases), ("double", self.double_diseases)):
                _, target[disease] = self.native["filter_" + mode](
                    [], list(terms), self.information, self.excluded, self.ontology)

        self.gene_diseases = defaultdict(list)

        for disease, genes in snapshot.disease_genes.items():
            for gene in genes:
                self.gene_diseases[gene].append(disease)

        native_lin = self.native["lin_sim"]

        def calculate(pair):
            left, right = pair

            if left != right and self.information[left] + self.information[right] == 0:
                return 0.0

            value = native_lin(pair)

            return value if math.isfinite(value) else 0.0

        # Review note: Similarity caches belong to one resource state
        # The closure captures this snapshot's ontology and information content.
        # Keep the cache on this model and clear it in close(); a global pair cache
        # would reuse scores across dates even when annotations changed.
        self.similarity = lru_cache(maxsize=analysis["similarity_cache_pairs"])(calculate)
        self.matrix = {term: SimilarityRow(term, self.similarity) for term in self.information}

    def score(self, query):
        patient, _ = self.native["filter_patient"](list(query), [], self.information, self.excluded, self.ontology)
        patient_scores, double_scores = {}, {}

        for disease in self.snapshot.diseases:
            patient_scores[disease] = self.native["score_patient"](
                patient, self.patient_diseases[disease], self.matrix, self.information, 1.0)
            double_scores[disease] = self.native["score_double"](
                patient, self.double_diseases[disease], self.matrix, self.information, 1.0)

        scores = self.native["gene_scores"]({"case": patient_scores}, {"case": double_scores},
                                           self.snapshot.disease_genes, self.gene_diseases)["case"]
        diseases = {key: patient_scores[key] + double_scores[key] for key in patient_scores}

        return scores, diseases, patient

    def close(self):
        if self.similarity is not None:
            self.similarity.cache_clear()

        self.matrix.clear()
        self.similarity = None
        self.native.clear()

        if self.ontology is not None:
            del self.ontology.get_descendants
            self.ontology = None
