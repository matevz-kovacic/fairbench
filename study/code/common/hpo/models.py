"""Shared dated ontology representation; no system-specific state."""

from dataclasses import dataclass


@dataclass(frozen=True)
class Ontology:
    parents: dict
    aliases: dict
    unresolved: frozenset
    version: str
    ambiguous: dict
    self_aliases: tuple = ()
    self_edges: tuple = ()

    def resolve(self, identifier):
        if identifier in self.parents:
            return identifier

        return self.aliases.get(identifier)


