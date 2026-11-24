"""
Unit: original_benchmarks.phen2disease.reporting
Layer: Subsystem
Purpose: Publish manuscript artifacts before acquired study inputs are released.
Contract: Require complete planned measurements, preserve source evidence and
          bind reports to frozen inputs. Never score or substitute patient data.
"""

import json
import zipfile
from pathlib import Path
from collections import Counter

from common import files

from original_benchmarks import checkpoints, fidelity, metrics, reports
from ..models import Resource

from . import analysis, document, export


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
    reports.provenance(directory, "phen2disease")
    render(directory)


def regenerate(directory):
    directory = Path(directory).resolve()
    reports.refresh(directory, "phen2disease", render)

    return Resource(directory, directory / "summary.json")


def render(directory):
    """Recalculate tables without acquiring data or rerunning a diagnostic system."""
    records = [json.loads(line) for line in (directory / "measurements.jsonl").read_text(encoding="utf-8").splitlines() if line]
    plan, summary = files.read_json(directory / "plan.json"), files.read_json(directory / "summary.json")
    fidelity.write(directory, "phen2disease", records)

    if summary.get("mode") == "reference":
        files.write_json(directory / "publication" / "scoring-policy.json", metrics.policy("phen2disease"))
        checkpoints.reference_report(directory, "phen2disease")

        return

    analysis.validate(records, plan)
    calculated = analysis.calculate(records, plan)
    calculated["patients"] = _patients(records, plan)
    calculated["snapshots"] = _snapshots(plan)
    calculated["published_counts"] = _published(files.read_json(directory / "invocation.json")["catalogue"])
    manuscript = document.create(summary, calculated, plan)
    publication = directory / "publication"
    files.write_json(publication / "scoring-policy.json", metrics.policy("phen2disease"))
    export.write(publication, calculated, manuscript)
    _manifest(directory, publication, summary)


def _patients(records, plan):
    jobs = {job["patient"]["patient_id"]: job for job in plan["jobs"]}
    output = []

    for row in records:
        job = jobs[row["patient_id"]]
        publication = row["publication"] or {}
        held = {key: row[key] for key in ("patient_id", "cohort", "gene_symbol", "gene_id", "disease_id", "pmid", "doi", "stratum", "stratum_basis", "date_basis", "exclusion")}
        held.update(input_sha256=job["patient"]["input_sha256"], publication_lower=publication.get("lower"), publication_upper=publication.get("upper"),
                    historical_state=job["state"]["id"] if job["state"] else None,
                    oldest_component_age_days=max(row["component_age_days"].values()) if row["component_age_days"] else None)

        for arm in ("rebuilt_reference", "historical"):
            for target in ("gene", "disease"):
                values = row["arms"].get(arm, {}).get(target, {})

                for key in ("present", "rank", "best", "worst", "tie_count", "candidate_count"):
                    held[arm + "_" + target + "_" + key] = values.get(key)

        output.append(held)

    return output


def _snapshots(plan):
    assigned = [job["state"] for job in plan["jobs"] if not job["exclusion"]]
    states = {state["id"]: state for state in assigned}
    counts = Counter(state["id"] for state in assigned)

    return [{"state_id": key, "patient_entries": counts[key], "component": kind, "date_bound": item["date"],
             "date_basis": item["date_basis"], "url": item["url"], "member": item.get("member"),
             "git_blob_sha1": item["git_blob_sha1"], "sha256": item.get("sha256")}
            for key, state in sorted(states.items()) for kind, item in state["components"].items()]


def _published(catalogue):
    return [{"cohort_or_subgroup": cohort, "top_k": int(key[3:]), "n": row["n"], "published_successes": value,
             "source": row["source"], "doi": catalogue["paper"]["doi"], "used_as_paired_reference": False}
            for cohort, row in catalogue["published_counts"].items() for key, value in row.items() if key.startswith("top")]


def _evidence(source, target):
    if not source.is_dir():
        raise ValueError("Publication evidence disappeared before reporting")

    with files.atomic_file(target) as temporary:
        with zipfile.ZipFile(temporary, "w", compression=zipfile.ZIP_DEFLATED) as archive:
            for path in sorted(source.rglob("*")):
                if path.is_file() and not path.name.endswith((".tmp", ".lock")):
                    archive.write(path, path.relative_to(source).as_posix())


def _manifest(directory, publication, summary):
    artifacts = [path for path in sorted(publication.iterdir()) if path.is_file() and path.name != "manifest.json"] + [directory / "report.html"]
    sources = [directory / name for name in ("summary.json", "measurements.jsonl", "plan.json", "patients.json", "datasets.json", "reference.json", "engine.json", "invocation.json", "implementation.zip")]
    sources.extend(sorted((directory / "states").glob("*.json")))
    sources.extend(directory / name for name in (checkpoints.DOCUMENT, checkpoints.MARKER, checkpoints.EVIDENCE) if (directory / name).is_file())
    identity = lambda path: {"path": path.relative_to(directory).as_posix(), "sha256": files.digest(path), "bytes": path.stat().st_size}
    files.write_json(publication / "manifest.json", {"schema_version": 1, "status": summary["status"],
        "bootstrap": {"draws": analysis.DRAWS, "base_seed": analysis.SEED, "unit": "source publication", "ci": "95% percentile"},
        "artifacts": [identity(path) for path in artifacts], "sources": [identity(path) for path in sources],
        "cohorts_pooled_as_independent_people": False, "exact_original_paper_replay": False})
