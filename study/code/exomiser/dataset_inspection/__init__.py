"""
Unit: exomiser.dataset_inspection
Layer: Orchestrator
Purpose: Coordinate deep semantic inspection and native engine integration checks.
Contract: Required checks raise on failure. Return evidence only after both
          stages complete. A successful engine exit alone is insufficient.
          Recheck all source and staged file identities after engine execution.
"""

from ..adapters import files, inspection
from . import engine_tests, semantics


def inspect(original, normalized, engine, workspace):
    # Phase 1: Inspect original and normalized resources independently.
    semantic_report = semantics.compare(original, normalized, engine, workspace)
    files.write_json(workspace["reports"] / "semantic-inspection.json", semantic_report)

    # Phase 2: Exercise the pinned engine and validate its expected outputs.
    engine_report = engine_tests.run(normalized, engine, workspace)

    # Phase 3: Ensure native execution did not alter any validated resource bytes.
    identities = inspection.verify_files(original, normalized)

    return {"status": "passed", "semantics": semantic_report, "engine_tests": engine_report, "post_execution_identities": identities}
