"""
Unit: original_benchmarks.reports
Layer: Adapter
Purpose: Regenerate completed reports from retained measurements without acquisition.
Contract: Keep measured inputs immutable, serialize against study runs, and publish
          the report package with rollback. Record the new reporting implementation.
"""

import os
import shutil
import tempfile
from datetime import datetime, timezone
from pathlib import Path

from common import files, locking


class RecoveryRequired(RuntimeError):
    """Report publication could not be rolled back; preserve its recovery files."""


def refresh(directory, system, render):
    directory = Path(directory).resolve()
    _completed(directory)

    with locking.exclusive(directory / "run.lock"):
        completed = _completed(directory)
        _verify_sources(directory)
        work = Path(tempfile.mkdtemp(prefix=".report-", dir=directory))
        failure = None

        try:
            sources = _snapshot(directory, work)
            provenance(work, system, previous=completed["publication_manifest_sha256"])
            render(work)

            for name, digest in sources.items():
                if files.digest(work / name) != digest or files.digest(directory / name) != digest:
                    raise ValueError("Reporting changed a retained measurement input: " + name)

            completed["publication_manifest_sha256"] = files.digest(work / "publication" / "manifest.json")
            files.write_json(work / "complete.json", completed)
            _publish(work, directory)

        except BaseException as error:
            failure = error
            raise

        finally:
            if not isinstance(failure, RecoveryRequired):
                try:
                    files.remove_tree(work, root=directory)

                except Exception as error:
                    if failure is None:
                        raise

                    failure.add_note("Report workspace cleanup failed: " + str(error))


def provenance(directory, system, *, previous=None):
    root = Path(__file__).resolve().parent
    paths = [Path(__file__), *sorted((root / system).rglob("*.py"))]
    paths.extend(root / name for name in ("metrics.py", "checkpoints.py", "fidelity.py", "temporal.py") if (root / name).is_file())
    sources = {path.relative_to(root).as_posix(): files.digest(path) for path in paths}
    files.write_json(Path(directory) / "publication" / "reporting.json", {
        "system": system, "generated_at": datetime.now(timezone.utc).isoformat(),
        "source_sha256": sources, "previous_publication_manifest_sha256": previous,
        "measurements_reused": previous is not None,
        "measured_implementation": "implementation.zip",
    })


def _completed(directory):
    marker = directory / "complete.json"

    if not marker.is_file():
        raise ValueError("Report-only mode requires a completed study: " + str(directory))

    completed = files.read_json(marker)

    if completed.get("status") != "complete":
        raise ValueError("Study is not complete")

    for name, key in (("summary.json", "summary_sha256"), ("publication/manifest.json", "publication_manifest_sha256")):
        if files.digest(directory / name) != completed.get(key):
            raise ValueError("Completed study identity changed: " + name)

    return completed


def _verify_sources(directory):
    manifest = files.read_json(directory / "publication" / "manifest.json")

    for item in manifest.get("sources", []):
        path = (directory / item["path"]).resolve()

        if not path.is_relative_to(directory) or files.digest(path) != item["sha256"]:
            raise ValueError("Retained report input changed: " + item["path"])

    # The original Exomiser manifest uses named identities instead of a sources list.
    item = manifest.get("native-comparisons.jsonl")

    if item and files.digest(directory / "native-comparisons.jsonl") != item["sha256"]:
        raise ValueError("Retained native comparisons changed")


def _snapshot(directory, work):
    sources = {}
    excluded = {"report.html", "complete.json", "status.json"}
    paths = [path for path in directory.iterdir() if path.is_file() and path.name not in excluded
             and path.suffix not in (".lock", ".tmp")]

    for name in ("states", "native-mismatches", "publication"):
        paths.extend(path for path in (directory / name).rglob("*") if path.is_file())

    for path in paths:
        if path.is_symlink() or path.is_junction() or path.resolve() != path:
            raise ValueError("Report input is a link: " + str(path))

        name = path.relative_to(directory)
        destination = work / name
        destination.parent.mkdir(parents=True, exist_ok=True)

        if path.suffix == ".zip":
            try:
                os.link(path, destination)

            except OSError:
                shutil.copyfile(path, destination)

        else:
            shutil.copyfile(path, destination)

        if name.parts[0] != "publication":
            sources[name.as_posix()] = files.digest(path)

    return sources


def _publish(work, directory):
    backup = work / "previous"
    backup.mkdir()
    moved = []

    try:
        for name in ("publication", "report.html", "complete.json"):
            (directory / name).replace(backup / name)
            moved.append(name)
            (work / name).replace(directory / name)

    except BaseException as error:
        failures = []

        for name in reversed(moved):
            try:
                if (directory / name).exists():
                    (directory / name).replace(work / name)

                (backup / name).replace(directory / name)

            except OSError as recovery_error:
                failures.append(str(recovery_error))

        if failures:
            raise RecoveryRequired("Report rollback needs recovery from " + str(work) + ": " + "; ".join(failures)) from error

        raise
