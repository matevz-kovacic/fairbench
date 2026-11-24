"""Read dated OBO terms, aliases and is-a edges without importing newer knowledge."""

import re
from collections import defaultdict
from graphlib import TopologicalSorter

from .models import Ontology


IDENTIFIER = re.compile(r"HP:[0-9]{7}\Z")


def read(path):
    terms, version = _terms(path)
    parents = {key: tuple(sorted(set(row["is_a"]) - {key})) for key, row in terms.items() if "true" not in row["is_obsolete"]}
    self_aliases = tuple(sorted(key for key, row in terms.items() if key in row["alt_id"]))
    self_edges = tuple(sorted(key for key in parents if key in terms[key]["is_a"]))
    obsolete = frozenset(set(terms) - set(parents))

    if "HP:0000001" not in parents or parents["HP:0000001"]:
        raise ValueError("HPO root is missing or has parents")

    for key, values in parents.items():
        if any(parent not in parents for parent in values):
            raise ValueError("HPO term has a missing or inactive parent: " + key)

    tuple(TopologicalSorter(parents).static_order())
    targets = defaultdict(set)

    for key, row in terms.items():
        for alias in row["alt_id"]:
            if alias == key:
                continue

            if alias in parents:
                raise ValueError("Ambiguous HPO alternate identifier: " + alias)

            targets[alias].add(key)

        if key in obsolete and len(row["replaced_by"]) == 1:
            targets[key].add(row["replaced_by"][0])

    ambiguous = {key: sorted(values) for key, values in targets.items() if len(values) != 1}
    redirects = {key: next(iter(values)) for key, values in targets.items() if key not in ambiguous}
    aliases = {}
    unresolved = set(obsolete) | set(ambiguous)

    for alias in redirects:
        target, visited = alias, set()

        while target in redirects:
            if target in visited:
                raise ValueError("Cyclic HPO alias: " + alias)

            visited.add(target)
            target = redirects[target]

        if target in parents:
            aliases[alias] = target

        elif target not in unresolved:
            raise ValueError("HPO replacement target is missing: " + target)

        else:
            unresolved.add(alias)

    return Ontology(parents, aliases, frozenset(unresolved), version, ambiguous, self_aliases, self_edges)


def _terms(path):
    terms, version, row = {}, "", None

    def finish():
        if row is None:
            return

        identifiers = row["id"]

        if len(identifiers) != 1 or identifiers[0] in terms:
            raise ValueError("Missing or duplicate HPO term identifier")

        for field in ("id", "alt_id", "is_a", "replaced_by"):
            if any(not IDENTIFIER.fullmatch(value) for value in row[field]):
                raise ValueError("Invalid HPO identifier in " + field)

        terms[identifiers[0]] = row

    with path.open(encoding="utf-8-sig") as stream:
        for line in stream:
            line = line.strip()

            if line.startswith("["):
                finish()
                row = defaultdict(list) if line == "[Term]" else None
                continue

            key, separator, value = line.partition(": ")

            if not separator:
                continue

            if key == "data-version":
                version = value

            if row is not None and key in ("id", "alt_id", "is_a", "replaced_by", "is_obsolete"):
                # Review note: OBO relationship qualifiers are not identifiers
                # OBO may append an ! comment or a {xref=...} qualifier to an ID.
                # Only the first token is the parent/alias identifier. Retaining the
                # qualifier would silently change the graph used for information content.
                row[key].append(value.split()[0])

    finish()

    if not terms or not version:
        raise ValueError("HPO ontology has no terms or release version")

    return terms, version
