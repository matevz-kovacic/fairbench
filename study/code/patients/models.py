"""Explicit handles passed between patient preparation and measurements."""

from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class PatientCatalogue:
    directory: Path
    manifest: Path
    patients: Path
    backgrounds_repository: Path
    backgrounds_vcfs: Path
    reference: Path
    normalizer: tuple[str, ...]


@dataclass(frozen=True)
class PatientInput:
    patient_id: str
    assembly: str
    sex: str
    hpo_ids: tuple[str, ...]
    vcf: Path
    manifest: Path
    sha256: str
    # None means an old input has not been audited, rather than no absent terms.
    excluded_hpo_ids: tuple[str, ...] | None = None


@dataclass(frozen=True)
class PreparedInputs:
    directory: Path
    manifest: Path
    entries: dict


class UnsupportedPatient(ValueError):
    """An explicitly unsupported input, distinct from an execution failure."""
