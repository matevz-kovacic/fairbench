"""
Unit: original_benchmarks.phen2gene.reporting
Layer: Subsystem
Purpose: Produce the manuscript package before study-owned inputs are released.
Contract: Require complete planned measurements; preserve date evidence and
          checksummed report artifacts. No acquisition, rescoring or main-study I/O.
"""

import json
import zipfile
from pathlib import Path

from common import files

from original_benchmarks import checkpoints, fidelity, metrics, reports
from ..models import Resource

from . import export, manuscript, statistics, tables


def run(resources, results, settings, study):
    # Phase 1: Preserve evidence before its input owner finalizes.
    study.reporter.update("reporting", stage="manuscript tables and supporting evidence")
    directory = results.directory
    publication = directory / "publication"
    if settings.mode != "historical":
        _evidence(resources.patients.directory / "publication_evidence", publication / "publication-evidence.zip")

    receipts = [{"path": path.relative_to(settings.directories.system).as_posix(), "receipt": files.read_json(path)}
                for path in sorted(settings.directories.system.rglob("*.json")) if path.name.endswith((".download.json", ".source.json"))]
    files.write_json(publication / "artifact-receipts.json", receipts)

    # Phase 2: Calculate and render exclusively from retained result files.
    reports.provenance(directory, "phen2gene")
    render(directory)


def regenerate(directory):
    directory = Path(directory).resolve()
    reports.refresh(directory, "phen2gene", render)

    return Resource(directory, directory / "summary.json")


def render(directory):
    """Recalculate tables without acquiring data or rerunning a diagnostic system."""
    records, summary, plan, invocation = _read(directory)
    fidelity.write(directory, "phen2gene", records)

    if summary.get("mode") == "reference":
        files.write_json(directory / "publication" / "scoring-policy.json", metrics.policy("phen2gene"))
        checkpoints.reference_report(directory, "phen2gene")

        return

    tables.validate(records, plan)
    calculated = tables.create(records, plan)
    text = manuscript.create(summary, calculated, invocation)
    publication = directory / "publication"
    files.write_json(publication / "scoring-policy.json", metrics.policy("phen2gene"))
    export.write(publication, calculated, text)
    _manifest(publication, directory, summary)


def _read(directory):
    records = [json.loads(line) for line in (directory / "measurements.jsonl").read_text(encoding="utf-8").splitlines() if line]

    return records, files.read_json(directory / "summary.json"), files.read_json(directory / "plan.json"), files.read_json(directory / "invocation.json")


def _evidence(source, destination):
    if not source.is_dir():
        raise ValueError("Raw publication evidence is missing before report finalization")

    with files.atomic_file(destination) as temporary:
        with zipfile.ZipFile(temporary, "w", compression=zipfile.ZIP_DEFLATED) as archive:
            for path in sorted(source.rglob("*")):
                if path.is_file() and not path.name.endswith((".tmp", ".lock")):
                    archive.write(path, path.relative_to(source).as_posix())


def _manifest(directory, results, summary):
    artifacts = sorted(path for path in directory.iterdir() if path.is_file() and path.name != "manifest.json")
    artifacts.append(results / "report.html")
    sources = [results / name for name in ("measurements.jsonl", "summary.json", "plan.json", "patients.json", "datasets.json", "invocation.json", "implementation.zip")]
    sources.extend(sorted((results / "states").glob("*.json")))
    sources.extend(results / name for name in (checkpoints.DOCUMENT, checkpoints.MARKER, checkpoints.EVIDENCE) if (results / name).is_file())
    files.write_json(directory / "manifest.json", {
        "schema_version": 1, "status": summary["status"], "scope": "original_author_benchmark_reconstruction",
        "bootstrap": {"draws": statistics.BOOTSTRAP_DRAWS, "base_seed": statistics.BOOTSTRAP_SEED,
                      "unit": "source PMID", "interval": "95% percentile; linear quantiles",
                      "estimand": "patient-weighted paired difference, reference minus comparator, percentage points"},
        "artifacts": [_identity(path, results) for path in artifacts],
        "sources": [_identity(path, results) for path in sources],
    })


def _identity(path, root):
    return {"path": Path(path).relative_to(root).as_posix(), "sha256": files.digest(path), "bytes": path.stat().st_size}
