"""Own temporal result publication, locks and this arm's acquired directories."""

from contextlib import contextmanager
import platform
import signal
import sys

from common import files, locking
from common.progress import Reporter

from .. import provenance
from ..execution import Study, _interrupted
from . import recovery


@contextmanager
def open(settings):
    parent = settings.directories.results
    directory = parent / ("fairbench-dry-run" if settings.dry_run else "fairbench")
    directory.mkdir(parents=True, exist_ok=True)
    lock = settings.directories.data / "locks" / ("exomiser-" + settings.study_id + ".lock")

    with locking.exclusive(lock), locking.exclusive(parent / "run.lock"), Reporter(directory) as reporter:
        previous = signal.signal(signal.SIGTERM, _interrupted)

        try:
            yield Study(directory, reporter, settings.dry_run)

        finally:
            signal.signal(signal.SIGTERM, previous)


def prepare(settings, study, original, plan, *, resume=False):
    directory = study.directory

    if resume:
        return recovery.prepare(settings, study, original, plan)

    files.delete_files([directory / name for name in ("complete.json", "summary.json", "measurements.jsonl", "checkpoint.json", "report.html", "manifest.json")])

    for name in ("states", "native", "publication", "continuations"):
        files.remove_tree(directory / name, root=directory)

    frozen = provenance.freeze(directory)
    files.write_json(directory / "plan.json", plan)
    files.write_json(directory / "invocation.json", {
        "study_id": settings.study_id, "study_date": settings.study_date.isoformat(),
        "patient_ids": settings.patient_ids, "dry_run": settings.dry_run,
        "deep_inspection": settings.deep_inspection, "python": sys.version, "platform": platform.platform(),
        "implementation_archive": frozen, "catalogue": files.read_json(settings.catalogue),
        "original_complete_sha256": original["complete_sha256"],
        "original_evidence_sha256": original["evidence_sha256"],
        "original_comparisons_sha256": original["comparison_sha256"],
        "original_implementation": original["original_implementation"],
    })

    return []


def finalize(settings, study):
    study.reporter.update("finalization", stage="release historical archives and tools")
    root = settings.directories.system

    for name in ("fairbench-engine", "fairbench-processing", "fairbench-work"):
        files.remove_tree(root / name, root=root)


def complete(study):
    paths = [path for path in sorted(study.directory.rglob("*")) if path.is_file()
             and path.name not in ("status.json", "run.lock", "complete.json", "manifest.json")
             and not path.name.endswith(".tmp")]
    identities = {path.relative_to(study.directory).as_posix(): files.identity(path) for path in paths}
    files.write_json(study.directory / "manifest.json", identities)
    files.write_json(study.directory / "complete.json", {
        "status": "complete", "manifest_sha256": files.digest(study.directory / "manifest.json"),
        "summary_sha256": files.digest(study.directory / "summary.json"),
        "dry_run": study.dry_run, "temporal_data_removed": True,
    })
    study.reporter.update("complete", stage="paired temporal comparison saved")
