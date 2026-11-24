"""Explicit shared resources, published by preparation and read by each system."""

from dataclasses import dataclass
from pathlib import Path

from patients.models import PatientCatalogue, PreparedInputs
from patients.references.models import PatientReferences
from patients.sources.models import PatientSources


@dataclass(frozen=True)
class CommonData:
    directory: Path
    sources: PatientSources
    references: PatientReferences
    patients: PatientCatalogue
    inputs: PreparedInputs | None = None
