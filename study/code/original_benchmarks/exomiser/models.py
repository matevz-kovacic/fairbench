"""
Unit: original_benchmarks.exomiser.models
Layer: Core
Purpose: Define explicit configuration, resource and subsystem handles.
Contract: These records contain pointers and policy only; they perform no I/O.
"""

from dataclasses import dataclass
from datetime import date
from pathlib import Path
from types import ModuleType


@dataclass(frozen=True)
class Directories:
    data: Path
    patients: Path
    system: Path
    results: Path


@dataclass(frozen=True)
class Settings:
    study_id: str
    study_date: date
    directories: Directories
    catalogue: Path
    patient_ids: tuple[str, ...] | None
    deep_inspection: bool
    dry_run: bool = False


@dataclass(frozen=True)
class Resource:
    directory: Path
    manifest: Path


@dataclass(frozen=True)
class Resources:
    patients: Resource
    engine: Resource
    reference: Resource
    datasets: Resource
    plan: Resource


@dataclass(frozen=True)
class Subsystems:
    """Module bindings supplied by the executable for independent resource owners.

    execution.open(settings) owns the run lock, provenance and progress context.
    Its exit records errors and never suppresses them. Each initializer returns
    a Resource and cleans its own temporary files if initialization fails.
    measurement owns snapshot workspaces and removes them on every exit.
    finalization releases all study-owned inputs, including the author cohort,
    after scientific results and their provenance have been persisted.
    """

    execution: ModuleType
    patients: ModuleType
    engine: ModuleType
    reference: ModuleType
    dataset_intervals: ModuleType
    planning: ModuleType
    measurement: ModuleType
    reporting: ModuleType
    finalization: ModuleType
    fairbench: ModuleType
