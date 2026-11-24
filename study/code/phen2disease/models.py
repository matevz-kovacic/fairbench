"""Explicit resource handles for the independent Phen2Disease lifecycle."""

from dataclasses import dataclass
from pathlib import Path

from common.hpo.models import Ontology


@dataclass(frozen=True)
class Engine:
    directory: Path
    manifest: Path
    sources: dict
    version: str


@dataclass(frozen=True)
class Datasets:
    directory: Path
    manifest: Path
    intervals: tuple[dict, ...]


@dataclass(frozen=True)
class Snapshot:
    directory: Path
    ontology: Ontology
    diseases: dict
    disease_genes: dict
    genes: dict
    provenance: dict
