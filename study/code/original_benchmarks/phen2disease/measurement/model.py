"""
Unit: original_benchmarks.phen2disease.measurement.model
Layer: Core
Purpose: Recompute information content and evaluate the pinned author equations.
Contract: Derive similarities exclusively from this state; bound cached rows.
          Native controls use unchanged author statements for every candidate.
"""

import math
from collections import Counter, defaultdict
from functools import lru_cache
from graphlib import TopologicalSorter

import numpy as np

from ..engine import native


NONCLINICAL = {"HP:0000005", "HP:0012823", "HP:0032223", "HP:0032443", "HP:0040279"}


class Model:
    def __init__(self, snapshot, sources):
        self.row = None
        self.ontology = None
        self.functions = {}

        try:
            self._prepare(snapshot, sources)

        except BaseException:
            self.close()
            raise

    def _prepare(self, snapshot, sources):
        self.snapshot = snapshot
        self.ancestors = {}

        for term in TopologicalSorter(snapshot.graph.parents).static_order():
            self.ancestors[term] = frozenset().union(*(self.ancestors[parent] | {parent} for parent in snapshot.graph.parents[term]))

        frequencies = Counter()

        for profile in snapshot.profiles.values():
            frequencies.update(set(profile).union(*(self.ancestors[term] for term in profile)))

        self.information = {term: -math.log2(count / len(snapshot.profiles)) for term, count in sorted(frequencies.items())}
        self.terms = list(self.information)
        self.indices = {term: index for index, term in enumerate(self.terms)}
        self.ic = np.array(list(self.information.values()))
        self.functions = native.load(sources, self.ancestors, self.information)
        self.ontology = native.ontology(sources["ontology.py"], snapshot.graph.parents)
        self.excluded = {term for term, ancestors in self.ancestors.items() if term == "HP:0000001" or term in NONCLINICAL or ancestors & NONCLINICAL}
        self.diseases = sorted(snapshot.profiles)
        self.profiles = {}

        for mode in ("patient", "double"):
            self.profiles[mode] = {disease: self.functions["filter_" + mode]([], list(snapshot.profiles[disease]),
                                   self.information, self.excluded, self.ontology)[1] for disease in self.diseases}

        self.packed = {mode: self._pack(values) for mode, values in self.profiles.items()}
        descendants = defaultdict(list)

        for index, term in enumerate(self.terms):
            for ancestor in self.ancestors[term]:
                descendants[ancestor].append(index)

        self.descendants = {key: np.array(value, dtype=np.intp) for key, value in descendants.items()}
        self.row = lru_cache(maxsize=256)(self._row)
        self.gene_diseases = defaultdict(list)

        for disease, genes in snapshot.links.items():
            for gene in genes:
                self.gene_diseases[gene].append(disease)

    def _pack(self, profiles):
        positions, starts, flattened = [], [], []

        for index, disease in enumerate(self.diseases):
            terms = profiles[disease]

            if not terms:
                continue

            positions.append(index)
            starts.append(len(flattened))
            flattened.extend(self.indices[term] for term in terms)

        return tuple(np.array(value, dtype=np.intp) for value in (positions, starts, flattened))

    def _row(self, term):
        maxima = np.zeros(len(self.terms))

        for ancestor in self.ancestors[term]:
            targets = self.descendants.get(ancestor)

            if targets is not None:
                maxima[targets] = np.maximum(maxima[targets], self.information[ancestor])

        denominator = self.ic + self.information[term]
        scores = np.divide(2 * maxima, denominator, out=np.zeros_like(maxima), where=denominator != 0)
        scores[self.indices[term]] = 1.0

        return scores

    def score(self, query):
        retained, _ = self.functions["filter_patient"](list(query), [], self.information, self.excluded, self.ontology)
        weights = np.array([self.information[term] for term in retained])
        similarities = np.array([self.row(term) for term in retained])
        components = {mode: self._component(mode, similarities, weights) for mode in self.packed}

        return self._aggregate(components), retained

    def _component(self, mode, similarities, weights):
        result = np.zeros(len(self.diseases))
        positions, starts, terms = self.packed[mode]

        if not len(weights) or not len(positions):
            return dict(zip(self.diseases, result))

        maxima = np.maximum.reduceat(similarities[:, terms], starts, axis=1)
        numerator = np.sum(maxima * weights[:, None], axis=0)
        denominator = np.full(len(positions), weights.sum())

        if mode == "double":
            numerator += np.add.reduceat(similarities.max(axis=0)[terms] * self.ic[terms], starts)
            denominator += np.add.reduceat(self.ic[terms], starts)

        result[positions] = np.divide(numerator, denominator, out=np.zeros_like(numerator), where=denominator != 0)

        return dict(zip(self.diseases, result))

    def _aggregate(self, components):
        genes = self.functions["gene_scores"]({"case": components["patient"]}, {"case": components["double"]},
                                              self.snapshot.links, self.gene_diseases)["case"]
        diseases = {key: float(components["patient"][key] + components["double"][key]) for key in self.diseases}

        return {key: float(value) for key, value in genes.items()}, diseases

    def verify(self, query):
        (genes, diseases), retained = self.score(query)
        matrix = {term: _NativeRow(term, self) for term in self.information}
        components = {}

        for mode in ("patient", "double"):
            components[mode] = {disease: self.functions["score_" + mode](retained, self.profiles[mode][disease], matrix,
                                  self.information, 1.0) for disease in self.diseases}

        expected = self._aggregate(components)
        maximum = 0.0

        for calculated, original in zip((genes, diseases), expected):
            if calculated.keys() != original.keys():
                raise ValueError("Batched and native author candidates differ")

            maximum = max(maximum, max((abs(value - original[key]) for key, value in calculated.items()), default=0.0))

        if maximum > 1e-12:
            raise ValueError("Batched scores differ from native author equations: " + str(maximum))

        return {"all_candidate_scores_compared": True, "maximum_absolute_difference": maximum,
                "tolerance": 1e-12, "gene_candidates": len(genes), "disease_candidates": len(diseases)}

    def close(self):
        if self.row:
            self.row.cache_clear()
            self.row = None

        self.functions.clear()

        if self.ontology is not None:
            del self.ontology.get_descendants
            self.ontology = None


class _NativeRow:
    def __init__(self, term, model):
        self.term, self.model = term, model

    def __getitem__(self, other):
        model, term = self.model, self.term

        if term != other and (not model.ancestors[term] & model.ancestors[other] or model.information[term] + model.information[other] == 0):
            return 0.0

        return float(model.functions["lin_sim"]((term, other)))
