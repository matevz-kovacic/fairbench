"""
Unit: original_benchmarks.lirical.dataset_inspection
Layer: Adapter
Purpose: Compare the original Java parser's complete state to normalized rows.
Contract: Opt-in software validation; independent counters detect column shifts,
          lost negations, frequency errors and missing ontology relationships.
"""

import math
from collections import Counter, defaultdict
from functools import lru_cache


FREQUENCIES = {"HP:0040280": 1.0, "HP:0040281": 0.895, "HP:0040282": 0.545,
               "HP:0040283": 0.17, "HP:0040284": 0.025, "HP:0040285": 0.0}


def inspect(snapshot, audit):
    # Phase 1: Compare every active ontology identifier and parent edge.
    expected_parents = {key: set(values) for key, values in snapshot.graph.parents.items()}
    actual_parents = {key: set(values) for key, values in audit["parents"].items()}

    if actual_parents != expected_parents:
        differences = [key for key in set(actual_parents) | set(expected_parents) if actual_parents.get(key) != expected_parents.get(key)]
        raise ValueError("Native ontology differs from normalized source: " + str(differences[:10]))

    # Phase 2: Independently classify each annotation according to native roots.
    expected = _profiles(snapshot)
    actual = audit["profiles"]

    if set(actual) != set(expected):
        raise ValueError("Native disease set differs from normalized source")

    maximum = 0.0

    for disease, profile in expected.items():
        for category in ("negative", "inheritance", "modifiers", "course"):
            if Counter(profile[category]) != Counter(actual[disease][category]):
                raise ValueError("Native annotation category mismatch: " + disease + " " + category)

        left, right = sorted(profile["positive"]), sorted(actual[disease]["positive"])

        if len(left) != len(right):
            raise ValueError("Native positive annotation count mismatch: " + disease)

        for (term, frequency), (native_term, native_frequency) in zip(left, right):
            if term != native_term or not math.isclose(frequency, native_frequency, rel_tol=0, abs_tol=1e-12):
                raise ValueError("Native annotation frequency mismatch: " + disease + " " + term)

            maximum = max(maximum, abs(frequency - native_frequency))

    # Phase 3: Retain compact checks after the normalized files are removed.
    return {"passed": True, "active_terms": len(expected_parents), "diseases": len(expected),
            "positive_annotations": sum(len(row["positive"]) for row in expected.values()),
            "negative_annotations": sum(len(row["negative"]) for row in expected.values()),
            "maximum_frequency_difference": maximum, "parser_errors": audit["parser_errors"]}


def _profiles(snapshot):
    graph = snapshot.graph

    @lru_cache(None)
    def ancestors(term):
        return {term} | set().union(*(ancestors(parent) for parent in graph.parents[term]))

    profiles = defaultdict(lambda: {key: [] for key in ("positive", "negative", "inheritance", "modifiers", "course")})

    with (snapshot.directory / "phenotype.hpoa").open(encoding="utf-8") as stream:
        next(stream)

        for line in stream:
            fields = line.rstrip("\r\n").split("\t")
            disease, qualifier, term = fields[0], fields[2], fields[3]
            parents = ancestors(term)

            if "HP:0000005" in parents:
                category = "inheritance"

            elif "HP:0012823" in parents:
                category = "modifiers"

            elif "HP:0031797" in parents:
                category = "course"

            else:
                category = "negative" if qualifier == "NOT" else "positive"

            value = (term, _frequency(fields[7], graph)) if category == "positive" else term
            profiles[disease][category].append(value)

    return dict(profiles)


def _frequency(value, graph):
    if not value:
        return 1.0

    if value.endswith("%"):
        return float(value[:-1]) * 0.01

    if "/" in value:
        numerator, denominator = map(int, value.split("/"))

        return numerator / denominator

    return FREQUENCIES[value] if graph.resolve(value) else 1.0
