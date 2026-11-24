"""Resource handles passed explicitly between LIRICAL subsystems."""

from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class Engine:
    directory: Path
    manifest: Path
    jar: Path
    classpath: str
    version: str
    transcripts: dict


@dataclass(frozen=True)
class Datasets:
    directory: Path
    manifest: Path
    intervals: tuple[dict, ...]


@dataclass(frozen=True)
class Snapshot:
    directory: Path
    variants: Path
    clinvar: Path
    provenance: dict
