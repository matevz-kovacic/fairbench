"""
Unit: original_benchmarks.checkpoints
Layer: Adapter
Purpose: Freeze reference measurements for independently repeatable temporal runs.
Contract: Restore only verified, compact study evidence. Never reuse a changed
          cohort, catalogue or scoring implementation, or alter the reference run.
"""

import copy
import html
import platform
import shutil
import sys
import zipfile
from importlib.metadata import version
from pathlib import Path

from common import files


DOCUMENT = "reference-checkpoint.json"
MARKER = "reference-complete.json"
EVIDENCE = "reference-evidence.zip"


def mode(reference_only, fairbench_only):
    if reference_only and fairbench_only:
        raise ValueError("Choose reference-only or Fairbench-only, not both")

    return "reference" if reference_only else "historical" if fairbench_only else "paired"


def read(system, settings):
    directory = settings.directories.results.parent
    marker = files.read_json(directory / MARKER)
    path = directory / DOCUMENT

    if path.is_symlink() or path.resolve().parent != directory or files.digest(path) != marker.get("sha256"):
        raise ValueError("Reference checkpoint identity changed")

    document = files.read_json(path)

    if files.digest(directory / EVIDENCE) != document.get("evidence_sha256"):
        raise ValueError("Reference input or publication evidence changed")

    if document["system"] != system or document["schema"] != 1:
        raise ValueError("Reference checkpoint belongs to a different benchmark")

    if document["catalogue_sha256"] != files.digest(settings.catalogue):
        raise ValueError("Catalogue changed since the reference run; repeat the reference")

    if document["scoring_contract"] != _contract(system):
        raise ValueError("Scoring implementation changed since the reference run; repeat the reference")

    if document.get("runtime") != _runtime():
        raise ValueError("Reference runtime changed or was not recorded; repeat the reference")

    if document["study_date"] != settings.study_date.isoformat() or document["dry_run"] != settings.dry_run:
        raise ValueError("Reference checkpoint uses a different study cutoff or validation mode")

    selected = list(settings.patient_ids) if settings.patient_ids else None

    if selected is not None and selected != document["patient_ids"]:
        raise ValueError("Fairbench-only mode must retain the reference patient selection")

    _validate(document)

    return document


def capture(system, resources, settings, study, records):
    _evidence(resources.patients.directory, study.directory / EVIDENCE)
    document = {
        "schema": 1, "system": system, "study_date": settings.study_date.isoformat(),
        "dry_run": settings.dry_run, "patient_ids": list(settings.patient_ids) if settings.patient_ids else None,
        "catalogue_sha256": files.digest(settings.catalogue), "scoring_contract": _contract(system),
        "runtime": _runtime(), "engine_identity": _engine(files.read_json(resources.engine.manifest)),
        "implementation_sha256": files.digest(study.directory / "implementation.zip"),
        "evidence_sha256": files.digest(study.directory / EVIDENCE),
        "resources": {name: files.read_json(getattr(resources, name).manifest)
                      for name in ("patients", "reference", "datasets", "plan")},
        "records": list(records.values()),
        "states": {path.name: files.read_json(path) for path in sorted((study.directory / "states").glob("*.json"))},
    }
    _validate(document)
    _write(study.directory, document)


def restore(document, name, settings, study, resource_type):
    manifest = settings.directories.system / name / "manifest.json"
    value = document["resources"][name]
    files.write_json(manifest, value)
    files.write_json(study.directory / (name + ".json"), value)

    return resource_type(manifest.parent, manifest)


def verify_engine(document, resource):
    if _engine(files.read_json(resource.manifest)) != document["engine_identity"]:
        raise ValueError("Executable, bridge or Java runtime differs from the saved reference")


def reuse(document, study):
    _validate(document)
    source = study.directory.parent / EVIDENCE

    if files.digest(source) != document["evidence_sha256"]:
        raise ValueError("Reference evidence changed before historical execution")

    with files.atomic_file(study.directory / EVIDENCE) as temporary:
        shutil.copyfile(source, temporary)

    _write(study.directory, document)

    for name, value in document["states"].items():
        files.write_json(study.directory / "states" / name, value)

    return {row["patient_id"]: copy.deepcopy(row) for row in document["records"]}


def reference_report(directory, system):
    """Publish reference evidence without inventing a temporal comparison."""
    directory = Path(directory)
    document = files.read_json(directory / DOCUMENT)
    _validate(document)
    publication = directory / "publication"
    summary = files.read_json(directory / "summary.json")
    files.write_json(publication / "reference-results.json", document["records"])
    title = system + " reference run"
    body = ("<h1>" + html.escape(title) + "</h1><p>Reference measurements: "
            + str(len(document["records"])) + ". No temporal accuracy difference has been measured in this run.</p>"
            + "<p>See fidelity.json for reproduction limits and reference-results.json for patient evidence.</p>"
            + ("<p><strong>Two-case software validation; not a research estimate.</strong></p>" if document["dry_run"] else ""))
    with files.atomic_file(directory / "report.html") as temporary:
        temporary.write_text("<!doctype html><meta charset='utf-8'><title>" + html.escape(title) + "</title>" + body,
                             encoding="utf-8")
    sources = [directory / name for name in (DOCUMENT, MARKER, EVIDENCE, "summary.json", "measurements.jsonl", "plan.json",
                                            "patients.json", "datasets.json", "reference.json", "engine.json",
                                            "invocation.json", "implementation.zip")]
    sources.extend(sorted((directory / "states").glob("*.json")))
    artifacts = [path for path in sorted(publication.iterdir()) if path.is_file() and path.name != "manifest.json"]
    artifacts.append(directory / "report.html")
    identity = lambda path: {"path": path.relative_to(directory).as_posix(), "sha256": files.digest(path)}
    files.write_json(publication / "manifest.json", {"schema_version": 1, "status": summary["status"],
                     "sources": [identity(path) for path in sources], "artifacts": [identity(path) for path in artifacts],
                     "temporal_comparison_performed": False})


def _write(directory, document):
    files.write_json(directory / DOCUMENT, document)
    files.write_json(directory / MARKER, {"sha256": files.digest(directory / DOCUMENT), "reference_complete": True})


def _evidence(source, destination):
    with files.atomic_file(destination) as temporary:
        with zipfile.ZipFile(temporary, "w", compression=zipfile.ZIP_DEFLATED) as archive:
            for path in sorted(source.rglob("*")):
                if path.is_symlink() or path.is_junction():
                    raise ValueError("Reference evidence contains a link")

                if path.is_file() and not path.name.endswith((".tmp", ".lock")):
                    archive.write(path, path.relative_to(source).as_posix())


def _validate(document):
    jobs = document["resources"]["plan"]["jobs"]
    records = document["records"]
    expected = {job["patient"]["patient_id"]: job for job in jobs}
    actual = {row["patient_id"]: row for row in records}

    if not expected or len(expected) != len(jobs) or len(actual) != len(records) or expected.keys() != actual.keys():
        raise ValueError("Reference checkpoint must contain each planned case exactly once")

    for name in document["states"]:
        if not isinstance(name, str) or any(value in name for value in ("/", "\\", ":", "\x00")) or not name.endswith(".json"):
            raise ValueError("Invalid checkpoint state filename")

    for identifier, row in actual.items():
        job = expected[identifier]
        arms = {"rebuilt_reference"}
        exclusion = job["exclusion"]

        if document["system"] == "phen2gene":
            from .phen2gene.measurement.scoring import replay_exclusion

            exclusion = replay_exclusion(exclusion, row["reference_check"])
            arms = {"released_reference"} if exclusion else {"released_reference", "rebuilt_reference"}

        if set(row["arms"]) != arms or row["exclusion"] != exclusion:
            raise ValueError("Reference checkpoint has missing, historical or inconsistent measurements: " + identifier)


def _contract(system):
    root = Path(__file__).parent
    paths = [root / "metrics.py"]

    if not paths[0].is_file():
        raise ValueError("Shared scoring contract source is missing")

    for name in ("engine", "dataset_normalization", "measurement"):
        source = root / system / name
        members = sorted(source.rglob("*.py")) + sorted(source.rglob("*.java"))

        if source.with_suffix(".py").is_file():
            members.append(source.with_suffix(".py"))

        if not members:
            raise ValueError("Scoring contract component is missing or empty: " + str(source))

        paths.extend(members)

    return {path.relative_to(root).as_posix(): files.digest(path) for path in paths}


def invalidate_history(directory):
    """Withdraw completion when a new reference supersedes its historical child."""
    child = Path(directory) / "fairbench"

    if not child.exists():
        return

    if child.resolve() != child.absolute():
        raise ValueError("Historical results directory contains a link")

    marker = child / MARKER
    prior = files.read_json(marker) if marker.is_file() else None
    files.write_json(child / "stale.json", {"reason": "reference_run_restarted", "previous_reference": prior})
    files.delete_files([child / "complete.json", marker])
    summary = child / "summary.json"
    record = files.read_json(summary) if summary.is_file() else {}
    record.update(status="stale_reference", reason="reference_run_restarted")
    files.write_json(summary, record)

    with files.atomic_file(child / "report.html") as temporary:
        temporary.write_text("<!doctype html><meta charset='utf-8'><title>Historical results require rerun</title>"
                             "<h1>Historical results are stale</h1><p>A new reference run has started. "
                             "Repeat the historical run against its completed checkpoint before using these results. "
                             "Previous measurement records remain for inspection.</p>", encoding="utf-8")


def _runtime():
    return {"python": sys.version, "architecture": platform.machine(), "numpy": version("numpy")}


def _engine(document):
    if isinstance(document, dict):
        return {key: _engine(value) for key, value in document.items() if key not in ("path", "jar", "classes", "sources")}

    if isinstance(document, list):
        return [_engine(value) for value in document]

    return document
