"""Explicit handles for Phrank's independently owned engine and snapshots."""

from dataclasses import dataclass
from pathlib import Path

from common.hpo.models import Ontology


@dataclass(frozen=True)
class Engine:
    directory: Path
    manifest: Path
    package: Path
    version: str


@dataclass(frozen=True)
class Datasets:
    directory: Path
    manifest: Path
    intervals: tuple[dict, ...]


@dataclass(frozen=True)
class Snapshot:
    directory: Path
    dag: Path
    annotations: Path
    ontology: Ontology
    genes: dict
    provenance: dict
