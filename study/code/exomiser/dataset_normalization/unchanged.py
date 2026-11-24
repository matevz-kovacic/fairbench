"""
Unit: exomiser.dataset_normalization.unchanged
Layer: Orchestrator
Purpose: Stage compatible native consumers unchanged.
Contract: Preserve byte identity. Exhaustive native inspection is an explicit option.
"""

from ..adapters import staging


def preserve(artifact, engine, workspace):
    return [staging.preserve(artifact, workspace)]
