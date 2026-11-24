"""
Unit: original_benchmarks.exomiser.execution
Layer: Adapter
Purpose: Own study locks, provenance, progress and durable completion.
Contract: Same study cannot run concurrently, including with different results
          directories. Failures propagate; diagnostic files cannot stop scoring.
"""

import platform
import signal
import sys
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path

from common import files, locking
from common.progress import Reporter

from . import provenance


@dataclass
class Study:
    directory: Path
    reporter: Reporter
    dry_run: bool = False


@contextmanager
def open(settings):
    directory = settings.directories.results
    directory.mkdir(parents=True, exist_ok=True)
    lock = settings.directories.data / "locks" / ("exomiser-" + settings.study_id + ".lock")

    with locking.exclusive(lock), locking.exclusive(directory / "run.lock"), Reporter(directory) as reporter:
        files.delete_files([directory / "complete.json"])
        files.delete_files([directory / "report.html"])
        files.delete_files([directory / "native-mismatch.json", directory / "native-comparisons.jsonl", directory / "summary.json"])
        files.remove_tree(directory / "native", root=directory)
        files.remove_tree(directory / "native-mismatches", root=directory)
        files.remove_tree(directory / "publication", root=directory)
        files.remove_tree(directory / "states", root=directory)
        frozen = provenance.freeze(directory)
        identities = provenance.implementation()
        files.write_json(directory / "invocation.json", {
            "study_id": settings.study_id, "study_date": settings.study_date.isoformat(),
            "patient_ids": settings.patient_ids, "deep_inspection": settings.deep_inspection,
            "dry_run": settings.dry_run, "python": sys.version, "platform": platform.platform(),
            "implementation_archive": frozen,
            "source_sha256": identities, "catalogue": files.read_json(settings.catalogue),
        })

        previous = signal.signal(signal.SIGTERM, _interrupted)

        try:
            yield Study(directory, reporter, settings.dry_run)

        finally:
            signal.signal(signal.SIGTERM, previous)


def _interrupted(number, frame):
    raise KeyboardInterrupt("Study interrupted by termination signal")


def complete(study, results):
    summary = files.read_json(results.manifest)
    files.write_json(study.directory / "complete.json", {
        "status": "complete", "summary_sha256": files.digest(results.manifest),
        "reproduction_status": summary["reproduction_status"],
        "all_replayed_genes_match": summary["all_replayed_genes_match"],
        "publication_manifest_sha256": files.digest(study.directory / "publication" / "manifest.json"),
        "temporary_work_removed": True, "system_data_removed": True,
        "dry_run": study.dry_run,
    })
    stage = "replay discrepancies recorded" if not summary["all_replayed_genes_match"] else "native replay matched"
    study.reporter.update("complete", stage=stage)
