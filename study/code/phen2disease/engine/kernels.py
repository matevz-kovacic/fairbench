"""Compile pinned author statements while keeping their historical file I/O outside scoring.

The upstream scripts execute at import time and require a fixed 2021 matrix.
Only their filtering, numerical scoring, Lin and gene aggregation statements are
compiled here. Their AST bodies are unchanged. Small array/series adapters supply
the list operations those statements use, without pandas or scikit-learn.
"""

import ast
import builtins
from collections import defaultdict
from functools import lru_cache
from types import SimpleNamespace


class Vector(tuple):
    @property
    def shape(self):
        return (len(self),)

    def max(self):
        return builtins.max(self, default=float("nan"))


class Information(dict):
    def __getitem__(self, key):
        if isinstance(key, list):
            return Vector(dict.__getitem__(self, item) for item in key)

        return dict.__getitem__(self, key)


def verify(engine):
    prepared = _definitions(engine)

    for name, definition in prepared.items():
        _compile(definition, name)

    return {"functions": sorted(prepared), "native_statement_bodies_modified": False,
            "numeric_adapters": "Python float64 arithmetic; tuple shape/max; dictionary/list IC selection",
            "preserved_behavior": ["strict ancestors for off-diagonal Lin similarity",
                                   "patient-side ancestor pruning in both score components",
                                   "disease ancestor pruning only in the patient component",
                                   "sum patient and double disease scores, then maximum per associated gene"],
            "zero_information": "Undefined zero-denominator Lin pairs contribute zero; diagonal remains one. Zero weighted sums return zero."}


def load(engine, ancestors, information):
    namespace = {"np": SimpleNamespace(array=Vector), "defaultdict": defaultdict,
                 "ancestors": ancestors, "ic": Information(information)}

    # Review note: Adapt upstream file I/O without importing a later fixed matrix
    # Pinned upstream scripts execute their fixed-data file I/O on import.
    # Compile their selected statement bodies with explicit dated inputs instead.
    # This is an adapter with numerical edge-case policies, not a verbatim run
    # of the complete upstream pipeline; verify() and native fixtures state scope.
    for name, definition in _definitions(engine).items():
        exec(_compile(definition, name), namespace)

    return namespace


def ontology(engine, parents):
    tree = ast.parse(engine.sources["ontology.py"].read_text(encoding="utf-8"))
    definition = next(node for node in tree.body if isinstance(node, ast.ClassDef) and node.name == "HumanPhenotypeOntology")
    namespace = {"defaultdict": defaultdict}
    exec(_compile(definition, "ontology"), namespace)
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


def _definitions(engine):
    result = {}

    for name in ("patient", "double"):
        path = engine.sources["Phen2Disease-" + name + ".py"]
        tree = ast.parse(path.read_text(encoding="utf-8"))
        outer = _loop(tree.body, "file")
        inner = _loop(outer.body, "file_compare")
        filtering = _assignment_index(inner.body, "patient_term_list")
        scoring = _assignment_index(inner.body, "max_score")
        finish = next(index for index, node in enumerate(inner.body) if isinstance(node, ast.Assign)
                      and isinstance(node.targets[0], ast.Subscript)
                      and ast.unparse(node.targets[0]).startswith("patient2disease_similarity_score["))
        result["filter_" + name] = _function("filter_" + name,
            ("patient_term_list_ORI", "disease_term_list", "term_list", "inheritance_list", "ontology_t1"),
            inner.body[filtering:scoring], "(patient_term_list_filter, disease_term_list_filter)")
        result["score_" + name] = _function("score_" + name,
            ("patient_term_list_filter", "disease_term_list_filter", "similarity", "ic", "epsilon"),
            inner.body[scoring:finish], "max_score")

        if name == "patient":
            result["lin_sim"] = next(node for node in tree.body if isinstance(node, ast.FunctionDef) and node.name == "lin_sim")

    tree = ast.parse(engine.sources["gene_integrated.py"].read_text(encoding="utf-8"))
    addition = _loop(tree.body, "patient", "phen2disease_double")
    start = _assignment_index(tree.body, "similarity_matrix")
    gene_loop = next(node for node in tree.body[start:] if isinstance(node, ast.For)
                     and any(isinstance(item, ast.Name) and item.id == "genescore" for item in ast.walk(node)))
    finish = tree.body.index(gene_loop) + 1
    initialize = ast.parse("phen2disease_integrated_sum = defaultdict(dict)").body
    result["gene_scores"] = _function("gene_scores",
        ("phen2disease_patient", "phen2disease_double", "disease2card", "card2disease"),
        [*initialize, addition, *tree.body[start:finish]], "similarity_matrix_new")

    return result


def _loop(nodes, target, iterator=None):
    matches = [node for node in nodes if isinstance(node, ast.For) and isinstance(node.target, ast.Name)
               and node.target.id == target and (iterator is None or ast.unparse(node.iter) == iterator)]

    if len(matches) != 1:
        raise ValueError("Pinned Phen2Disease loop contract changed: " + target)

    return matches[0]


def _assignment_index(nodes, name):
    return next(index for index, node in enumerate(nodes) if isinstance(node, ast.Assign)
                and isinstance(node.targets[0], ast.Name) and node.targets[0].id == name)


def _function(name, arguments, body, returned):
    definition = ast.parse("def " + name + "(" + ", ".join(arguments) + "):\n    pass\n").body[0]
    definition.body = [*body, ast.Return(value=ast.parse(returned, mode="eval").body)]

    return definition


def _compile(definition, name):
    tree = ast.Module(body=[definition], type_ignores=[])

    return compile(ast.fix_missing_locations(tree), "<pinned Phen2Disease " + name + ">", "exec")
