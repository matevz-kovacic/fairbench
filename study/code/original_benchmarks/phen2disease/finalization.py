"""
Unit: original_benchmarks.phen2disease.finalization
Layer: Subsystem
Purpose: Release this benchmark's acquired system data after durable results.
Contract: All acquired inputs, including the author cohort, belong to this study.
          Results survive. Main experiment paths are never inspected or removed.
"""

from common import files


def run(resources, results, settings, study):
    files.read_json(results.manifest)
    files.read_json(study.directory / "publication" / "manifest.json")
    study.reporter.update("finalization", stage="release original Phen2Disease system data")
    files.remove_tree(settings.directories.system, root=settings.directories.data)
