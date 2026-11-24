"""
Unit: original_benchmarks.exomiser.measurement
Layer: Subsystem
Purpose: Replay original inputs and compare all scored genes against the deposit.
Contract: Record discrepancies as audit findings without claiming reproduction.
          Execution errors still fail. Release native outputs after comparison.
"""

import json

from common import files

from ..engine import native
from ..models import Resource
from . import comparison


def run(resources, settings, study):
    engine = files.read_json(resources.engine.manifest)
    cases = {case["patient_id"]: case for case in files.read_json(resources.patients.manifest)["cases"]}
    identifiers = files.read_json(resources.plan.manifest)["replay_patients"]
    records = []
    destination = study.directory / "native-comparisons.jsonl"

    # Phase 1: Run bounded native batches so completed patient scratch can be released.
    for start in range(0, len(identifiers), 64):
        batch = identifiers[start:start + 64]
        log = study.directory / "native" / (f"batch-{start // 64:04d}.log")

        with native.evaluate(engine, resources.patients, batch, settings.directories.system / "work", study.reporter, log) as (paths, execution):
            for identifier, path in paths.items():
                published_path = resources.reference.directory / "rankings" / (identifier + ".tsv")
                records.append(comparison.record(cases[identifier], published_path, path, study.directory,
                                                 inspect=settings.deep_inspection))
                files.delete_files([path])

        # Preserve completed checks even if a later native batch cannot execute.
        with files.atomic_file(destination) as temporary:
            with temporary.open("w", encoding="utf-8") as output:
                for row in records:
                    output.write(json.dumps(row) + "\n")

    # Phase 2: Publish distinct denominators for deposited outputs and native replay.
    baseline = files.read_json(resources.reference.manifest)
    matched = sum(row["all_gene_scores_and_ranks_match"] for row in records)
    summary = {"scope": "original_reproduction_and_historical_coverage", "published": baseline["counts"],
               "published_count_match": baseline["published_count_match"], "native_cases": len(records),
               "all_replayed_genes_match": matched == len(records),
               "matched_native_cases": matched, "mismatched_native_cases": len(records) - matched,
               "reproduction_status": "matched" if matched == len(records) else "discrepancies_found",
               "gene_comparisons": sum(row["published_candidates"] for row in records),
               "native_replay_is_full_cohort": len(records) == len(cases), "dry_run": settings.dry_run,
               "historical_execution_tested": False, "contamination_effect_estimated": False}
    manifest = study.directory / "summary.json"
    files.write_json(manifest, summary)

    return Resource(study.directory, manifest)
