"""
Unit: exomiser.dataset_inspection.semantics
Layer: Orchestrator
Purpose: Compare the complete required historical and normalized resource contents.
Contract: Cover artifact completeness, decoded table contents and missingness,
          network floats and indices, transcript fields and allele semantics.
          Record exhaustive versus sampled coverage, implementation identities,
          declared translations and limitations. Reject missing required checks,
          undeclared losses and fabricated values.
"""

from ..adapters import files, inspection
from . import semantic_checks


def compare(original, normalized, engine, workspace):
    # Phase 1: Bind the files being checked to acquisition and normalization.
    identities = inspection.verify_files(original, normalized)
    reports = []

    # Phase 2: Fully traverse each consumer with its appropriate native reader.
    for artifact in normalized["artifacts"]:
        result = semantic_checks.inspect(artifact, engine, workspace)
        reports.append({"artifact": artifact["id"], "operation": artifact["operation"], "result": result})
        files.write_json(workspace["reports"] / "semantic-progress.json", reports)

    return {"identities": identities, "artifacts": reports}
