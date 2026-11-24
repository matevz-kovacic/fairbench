"""Explicit handles for acquired patient sources; no filesystem discovery by consumers."""

from dataclasses import dataclass
from datetime import date, datetime
from pathlib import Path


@dataclass(frozen=True)
class SourceFile:
    name: str
    path: Path
    sha256: str
    bytes: int


@dataclass(frozen=True)
class SourceRelease:
    name: str
    version: str
    available_at: datetime
    files: tuple[SourceFile, ...]


@dataclass(frozen=True)
class PatientSources:
    directory: Path
    manifest: Path
    study_date: date
    releases: tuple[SourceRelease, ...]
