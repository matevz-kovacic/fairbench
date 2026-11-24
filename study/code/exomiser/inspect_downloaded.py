"""Inspect every locally downloaded release, retaining status and deleting work.

The batch freezes its local inventory, uses production normalization/inspection,
and runs each job in a fresh interpreter. Dataset acquisition cannot use the
network. Complete historical pairs receive both native analyses; standalone
components receive exhaustive content inspection. Failed pairs get independent
component checks so a failure in one resource cannot hide the other component.
"""

import argparse
import json
import re
import shutil
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch

from . import dataset_inspection, dataset_normalization, dataset_processing, exomiser_engine
from common import http, local_sources
from .adapters import configuration, files
from .dataset_inspection import semantics
from .dataset_intervals.intervals import processing_inputs
from .dataset_processing import acquisition, storage


def _now():
    return datetime.now(timezone.utc).isoformat()


def _inventory(settings):
    data = settings["data_root"].resolve()
    plan = files.read_json(data / "exomiser" / settings["study_date"].isoformat()
                           / "dataset_intervals" / "intervals.json")
    pins = {Path(value["path"]).resolve(): value
            for value in local_sources.catalogue(data / "exomiser").values()}
    archives = {}

    for path in sorted((data / "raw").rglob("*.zip")):
        match = re.fullmatch(r"(\d{4})_(hg19|hg38|phenotype)\.zip", path.name)
        if not match:
            continue
        release, component = match.groups()
        key = component + ":" + release
        if key in archives:
            raise ValueError("Duplicate local archive for " + key)
        resource = plan["resources"][key]
        pin = pins.get(path.resolve())
        identity = pin or files.identity(path.resolve())
        archives[key] = {"resource": resource, "path": str(path.resolve()),
                         "sha256": identity["sha256"], "bytes": path.stat().st_size,
                         "pin_basis": "existing_manifest" if pin else "local_fingerprint_at_batch_start"}

    intervals = [row for row in processing_inputs(plan)
                 if row["genome_resource"] in archives and row["phenotype_resource"] in archives]
    covered = {row[field] for row in intervals for field in ("genome_resource", "phenotype_resource")}
    jobs = [{"id": "component_" + key.replace(":", "_"), "kind": "component", "keys": [key]}
            for key in sorted(set(archives) - covered)]
    jobs.extend({"id": row["id"], "kind": "interval", "keys": [row["genome_resource"], row["phenotype_resource"]],
                 "interval": row} for row in intervals)
    return {"created_utc": _now(), "study_date": settings["study_date"].isoformat(),
            "archives": archives, "jobs": jobs}


def _run_job(root, job_id):
    settings = configuration.read_settings()
    manifest = files.read_json(root / "inventory.json")
    job = next(row for row in manifest["jobs"] if row["id"] == job_id)
    cache = local_sources.read_catalogue(settings["cache_manifest"], settings["data_root"] / "raw") if settings["cache_manifest"] else {}
    engine = exomiser_engine.initialize(settings["study_date"], settings["data_root"] / "exomiser", cache)
    for held in manifest["archives"].values():
        candidate = {key: held[key] for key in ("path", "sha256", "bytes")}
        for url in held["resource"]["download_urls"]:
            engine["local_sources"][url] = candidate

    if job["kind"] == "interval":
        interval = job["interval"]
    else:
        component = manifest["archives"][job["keys"][0]]["resource"]
        interval = {"id": job["id"], "assembly": "hg38" if component["component"] == "phenotype" else component["component"],
                    "phenotype" if component["component"] == "phenotype" else "genome": component}

    workspace = storage.prepare_workspace(root / "attempts", interval)
    result = {"job": job, "started_utc": _now(),
              "status": "running", "work": str(workspace["work"])}
    failure = None
    started = time.monotonic()
    try:
        files.write_json(root / "results" / (job_id + ".json"), result)
        with patch.object(http, "download_file", side_effect=ValueError("This batch only uses existing local dataset archives")):
            if job["kind"] == "interval":
                inspection = dataset_processing._prepare(interval, engine, workspace, deep_inspection=True)
            else:
                storage.record_phase(workspace, "acquisition")
                artifacts, receipt = acquisition._component(component, engine, workspace)
                original = {"interval": interval, "artifacts": artifacts, "archives": [receipt]}
                files.write_json(workspace["reports"] / "acquisition.json", original)
                storage.record_phase(workspace, "normalization")
                normalized = dataset_normalization.normalize(original, engine, workspace)
                storage.save_normalization(workspace, normalized)
                storage.record_phase(workspace, "deep_inspection")
                comparison = semantics.compare(original, normalized, engine, workspace)
                files.write_json(workspace["reports"] / "semantic-inspection.json", comparison)
                inspection = {"semantics": comparison, "engine_tests": [],
                              "limitation": "Component content inspection; native integration requires a complete historical genome/phenotype pair."}
            storage.save_report(workspace, interval, engine, inspection)
            result["status"] = "passed" if inspection.get("engine_tests") else "semantics_passed"
    except BaseException as error:
        failure = error
        result.update(status="failed", error=str(error), exception_type=type(error).__name__)
        storage.record_failure(workspace, error)
    finally:
        _finish_job(root, workspace, result, failure, started)
    return 0 if result["status"] in ("passed", "semantics_passed") and result["work_removed"] and result["outputs_removed"] else 1


def _finish_job(root, workspace, result, failure, started):
    try:
        result.update(_inspection_status(workspace, result))
        if failure is not None:
            _describe_failure(workspace, result)
    except BaseException as error:
        result.update(status="failed", status_error=str(error))
        failure = failure or error
    finally:
        # Diagnostics are secondary: their failure cannot prevent releasing data.
        _cleanup_attempt(root, workspace, result, failure)
    result.update(seconds=time.monotonic() - started, finished_utc=_now())
    result.pop("work", None)
    files.write_json(root / "results" / (result["job"]["id"] + ".json"), result)


def _describe_failure(workspace, result):
    # Emit diagnostics for the active review, without retaining native outputs.
    recent = sorted(workspace["reports"].glob("*.log"), key=lambda path: path.stat().st_mtime)[-4:]
    for log in recent:
        lines = log.read_text(encoding="utf-8", errors="replace").splitlines()
        print(log.name, "\n".join(lines[-35:]), flush=True)
        cause = next((line for line in lines if "Exception:" in line or "Error:" in line), None)
        if cause:
            result["failure_reason"] = cause[:1000]


def _cleanup_attempt(root, workspace, result, failure):
    try:
        storage.cleanup(workspace, failure)
    except BaseException as error:
        result.update(status="failed", cleanup_error=str(error))
    result["work_removed"] = not workspace["work"].exists()
    # These are this attempt's own generated outputs, under the frozen batch root.
    try:
        storage._check_paths(workspace)
        storage._check_tree(workspace["reports"], workspace)
        if not workspace["reports"].resolve().is_relative_to((root / "attempts" / "reports").resolve()):
            raise ValueError("Refusing report deletion outside this batch")
        shutil.rmtree(workspace["reports"])
    except BaseException as error:
        result.update(status="failed", output_cleanup_error=str(error))
    result["outputs_removed"] = not workspace["reports"].exists()
    if not result["work_removed"] or not result["outputs_removed"]:
        result["status"] = "failed"


def _inspection_status(workspace, result):
    reports = workspace["reports"]
    phase_path = reports / "phase.json"
    phase = files.read_json(phase_path)["phase"] if phase_path.exists() else "preparation"
    normalized = (reports / "normalization.json").exists()
    inspected = (reports / "semantic-inspection.json").exists()
    match result["job"]["kind"], result["status"], inspected:
        case "component", _, _:
            native = "requires_complete_pair"
        case "interval", "passed", True:
            native = "passed"
        case "interval", _, True:
            native = "failed"
        case _:
            native = "not_run"
    return {
        "normalization": "passed" if normalized else "failed" if phase == "normalization" else "not_run",
        "semantic_inspection": "passed" if inspected else "failed" if phase == "deep_inspection" else "not_run",
        "native_integration": native,
    }


def _summarize(root, state):
    manifest = files.read_json(root / "inventory.json")
    results = [files.read_json(path) for path in sorted((root / "results").glob("*.json"))]
    coverage = {}
    for key, held in manifest["archives"].items():
        attempts = [row for row in results if key in row["job"]["keys"]]
        passing = [row for row in attempts if row.get("semantic_inspection") == "passed"
                   and row.get("work_removed", False) and row.get("outputs_removed", False)]
        status = "passed" if any(row["status"] == "passed" for row in passing) else "semantics_passed" if passing else "unvalidated"
        coverage[key] = {"path": held["path"], "status": status,
                         "attempts": [row["job"]["id"] for row in attempts]}
    report = {"state": state, "updated_utc": _now(), "archives": coverage, "jobs": results,
              "passed_archives": sum(row["status"] in ("passed", "semantics_passed") for row in coverage.values()),
              "total_archives": len(coverage),
              "native_intervals_passed": sum(row["job"]["kind"] == "interval" and row.get("native_integration") == "passed" for row in results),
              "total_intervals": sum(job["kind"] == "interval" for job in manifest["jobs"]),
              "all_work_removed": all(row.get("work_removed", False) for row in results)
                                  and not any((root / "attempts" / "work").glob("*")),
              "all_outputs_removed": all(row.get("outputs_removed", False) for row in results)
                                     and not any((root / "attempts" / "reports").glob("*"))}
    files.write_json(root / "report.json", report)
    lines = ["Downloaded Exomiser dataset normalization status", "State: " + state,
             "Updated UTC: " + report["updated_utc"],
             f"Archives passing content checks: {report['passed_archives']}/{report['total_archives']}",
             f"Complete intervals passing native checks: {report['native_intervals_passed']}/{report['total_intervals']}",
             "Each job uses complete native-reader inspection, without record sampling.",
             "Standalone components: exhaustive content checks. Complete intervals: content checks plus both native analyses.",
             "Original archives are retained. Per-attempt working data is deleted before advancing.",
             "All working data removed: " + str(report["all_work_removed"]),
             "All generated outputs removed: " + str(report["all_outputs_removed"]), ""]
    for key, row in coverage.items():
        lines.append(key + "\t" + row["status"] + "\t" + row["path"])
    lines.append("")
    for row in results:
        lines.extend([row["job"]["id"] + "\t" + row["status"],
                      "  Normalization: " + row.get("normalization", "not_run"),
                      "  Content inspection: " + row.get("semantic_inspection", "not_run"),
                      "  Native integration: " + row.get("native_integration", "not_run"),
                      "  Working data removed: " + str(row.get("work_removed", False)),
                      "  Outputs removed: " + str(row.get("outputs_removed", False))])
        if row.get("error"):
            lines.append("  Failure: " + row.get("failure_reason", row["error"]))
    with files.atomic_file(root / "report.txt") as temporary:
        temporary.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--run-job")
    parser.add_argument("--retry-failed", action="store_true")
    args = parser.parse_args()
    root = args.output.resolve()
    workspace_root = Path(__file__).resolve().parents[1]
    if not root.is_relative_to(workspace_root / "data" / "exomiser"):
        parser.error("Batch output must be beneath the project's data/exomiser directory")
    root.mkdir(parents=True, exist_ok=True)
    (root / "results").mkdir(exist_ok=True)
    if args.run_job:
        return _run_job(root, args.run_job)
    if not (root / "inventory.json").exists():
        files.write_json(root / "inventory.json", _inventory(configuration.read_settings()))
    manifest = files.read_json(root / "inventory.json")
    _summarize(root, "running")
    if not _run_jobs(root, manifest["jobs"], args.retry_failed):
        return 1
    summary = _summarize(root, "initial_pass_finished")
    # An interval failure must not prevent separate inspection of its other component.
    additional = [{"id": "component_" + key.replace(":", "_"), "kind": "component", "keys": [key]}
                  for key, row in summary["archives"].items() if row["status"] not in ("passed", "semantics_passed")
                  and not any(job["id"] == "component_" + key.replace(":", "_") for job in manifest["jobs"])]
    if additional:
        manifest["jobs"].extend(additional)
        files.write_json(root / "inventory.json", manifest)
        if not _run_jobs(root, additional, False):
            return 1
        summary = _summarize(root, "component_checks_finished")
    failures = any(row["status"] not in ("passed", "semantics_passed") for row in summary["jobs"])
    _summarize(root, "finished_with_failures" if failures else "passed")
    return int(failures)


def _run_jobs(root, jobs, retry_failed):
    for job in jobs:
        result_path = root / "results" / (job["id"] + ".json")
        if result_path.exists():
            result = files.read_json(result_path)
            if not result.get("work_removed", False) or not result.get("outputs_removed", False):
                _summarize(root, "stopped_for_unfinished_attempt")
                return False
            if result["status"] in ("passed", "semantics_passed") or not retry_failed:
                continue
        print(_now(), "START", job["id"], flush=True)
        subprocess.run([sys.executable, "-B", "-u", "-m", "exomiser.inspect_downloaded",
                        "--output", str(root), "--run-job", job["id"]], check=False)
        summary = _summarize(root, "running")
        print(_now(), "FINISHED", job["id"], summary["passed_archives"], "/", summary["total_archives"], flush=True)
        result = files.read_json(result_path) if result_path.exists() else {}
        if not result.get("work_removed", False) or not result.get("outputs_removed", False):
            _summarize(root, "stopped_for_cleanup_failure")
            return False
    return True


if __name__ == "__main__":
    raise SystemExit(main())
