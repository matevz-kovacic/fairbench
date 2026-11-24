"""
Unit: exomiser.dataset_inspection.engine_tests
Layer: Orchestrator
Purpose: Exercise the selected native engine against the normalized resources.
Contract: Require the prepared executable/runtime and all supporting resources.
          Check actual resource configuration, exit status, expected case outputs
          and their validity. Save logs and identities in the report directory;
          never use a Python ranking fallback or rank improvement as a pass rule.
"""

from ..adapters import java, native_tests
from . import native_queries


def run(normalized, engine, workspace):
    # Phase 1: Prepare fixed tests with explicit component versions and input hashes.
    jobs = native_tests.prepare(normalized, engine, workspace)
    genome = next(artifact for artifact in normalized["artifacts"]
                  if artifact["role"] == "relational" and artifact["component"] != "phenotype")
    reports = [native_queries.inspect(genome, engine, workspace)]

    # Phase 2: Check both process success and complete valid native outputs.
    for job in jobs:
        execution = java.execute(job["arguments"], workspace, "engine-" + job["name"], cwd=workspace["work"])
        reports.append(native_tests.validate(job, execution, workspace))

    return reports
