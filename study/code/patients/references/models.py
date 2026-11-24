"""Shared reference locations and their frozen acquisition manifest."""

from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class PatientReferences:
    directory: Path
    manifest: Path
    publication_cache: Path
    gene_identifiers: Path
    reference: Path
    normalizer: tuple[str, ...]
