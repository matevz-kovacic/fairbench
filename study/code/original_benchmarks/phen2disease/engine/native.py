"""
Unit: original_benchmarks.phen2disease.engine.native
Layer: Adapter
Purpose: Execute unchanged scoring statements from checksum-pinned author scripts.
Contract: Extract numerical/filtering bodies only; exclude all upstream file I/O.
          Native controls evaluate every candidate, including absent/zero queries.
"""

import ast
import hashlib
from collections import defaultdict
from functools import lru_cache
from pathlib import Path
from types import SimpleNamespace

import numpy as np


class Information(dict):
    def __getitem__(self, key):
        if isinstance(key, list):
            return np.array([dict.__getitem__(self, item) for item in key])

        return dict.__getitem__(self, key)


def inspect(sources):
    definitions = _definitions(sources)

    for definition in definitions.values():
        _compile(definition)

    return {"native_statement_bodies_modified": False,
            "functions": {key: hashlib.sha256(ast.dump(value, include_attributes=False).encode()).hexdigest()
                          for key, value in definitions.items()}}


def load(sources, ancestors, information):
    namespace = {"np": np, "defaultdict": defaultdict, "ancestors": ancestors, "ic": Information(information)}

    for definition in _definitions(sources).values():
        exec(_compile(definition), namespace)

    return namespace


def ontology(source, parents):
    tree = _parse(source)
    definition = next(node for node in tree.body if isinstance(node, ast.ClassDef) and node.name == "HumanPhenotypeOntology")
    namespace = {"defaultdict": defaultdict}
    exec(_compile(definition), namespace)
    instance = dict.__new__(namespace["HumanPhenotypeOntology"])

    for term, values in parents.items():
        instance[term] = SimpleNamespace(parents=set(values), children=set())

    for term, values in parents.items():
        for parent in values:
            instance[parent].children.add(term)

    original = instance.get_descendants
    cached = lru_cache(maxsize=len(parents) + 1)(lambda values: frozenset(original(values)))
    instance.get_descendants = lambda values: cached(tuple(values))

    return instance


def _definitions(sources):
    functions = {}

    for mode in ("patient", "double"):
        tree = _parse(sources["Phen2Disease-" + mode + ".py"])
        statements = _loop(_loop(tree.body, "file").body, "file_compare").body
        start = _assignment(statements, "patient_term_list")
        scoring = _assignment(statements, "max_score")
        finish = next(index for index, node in enumerate(statements) if isinstance(node, ast.Assign)
                      and ast.unparse(node.targets[0]).startswith("patient2disease_similarity_score["))
        functions["filter_" + mode] = _function("filter_" + mode,
            "patient_term_list_ORI, disease_term_list, term_list, inheritance_list, ontology_t1",
            statements[start:scoring], "(patient_term_list_filter, disease_term_list_filter)")
        functions["score_" + mode] = _function("score_" + mode,
            "patient_term_list_filter, disease_term_list_filter, similarity, ic, epsilon",
            statements[scoring:finish], "max_score")

        if mode == "patient":
            functions["lin_sim"] = next(node for node in tree.body if isinstance(node, ast.FunctionDef) and node.name == "lin_sim")

    tree = _parse(sources["gene_integrated.py"])
    addition = _loop(tree.body, "patient", "phen2disease_double")
    start = _assignment(tree.body, "similarity_matrix")
    finish = next(index + 1 for index, node in enumerate(tree.body[start:], start)
                  if isinstance(node, ast.For) and any(isinstance(item, ast.Name) and item.id == "genescore" for item in ast.walk(node)))
    functions["gene_scores"] = _function("gene_scores", "phen2disease_patient, phen2disease_double, disease2card, card2disease",
        [*ast.parse("phen2disease_integrated_sum = defaultdict(dict)").body, addition, *tree.body[start:finish]], "similarity_matrix_new")

    return functions


def _parse(path):
    return ast.parse(Path(path).read_text(encoding="utf-8"))


def _loop(nodes, target, iterator=None):
    found = [node for node in nodes if isinstance(node, ast.For) and ast.unparse(node.target) == target
             and (iterator is None or ast.unparse(node.iter) == iterator)]

    if len(found) != 1:
        raise ValueError("Pinned author loop changed: " + target)

    return found[0]


def _assignment(nodes, name):
    return next(index for index, node in enumerate(nodes) if isinstance(node, ast.Assign) and ast.unparse(node.targets[0]) == name)


def _function(name, arguments, body, returned):
    definition = ast.parse("def " + name + "(" + arguments + "):\n    pass").body[0]
    definition.body = [*body, ast.Return(ast.parse(returned, mode="eval").body)]

    return definition


def _compile(definition):
    return compile(ast.fix_missing_locations(ast.Module(body=[definition], type_ignores=[])), "<pinned Phen2Disease>", "exec")
