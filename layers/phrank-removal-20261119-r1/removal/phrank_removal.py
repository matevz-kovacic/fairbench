"""Sealed source-removal execution for Phrank at the fixed final release.

What it does. For every patient the temporal run's catalogue accepted, Phrank
is scored twice at the final resource release: on the release as published
(untreated), and on the release after the phenotype associations supported
only by the patient's own publication have been removed (removed). The
operation, the population and the gates are fixed in removal-plan.json before
any scoring; this program refuses to run against another plan.

What it reuses, unchanged. The filter is source_removal.py, the preserved
implementation. Everything else is the temporal experiment's own code inside
the image this program runs in: its normalizer, its native Phrank session, its
independent reference calculation, its measurement of one patient and its cell
store. Nothing here ranks, scores or assigns credit by itself.

What it reads from the temporal run, read-only: the Phrank result directory
(for the final state's recorded identities and cells), the patient catalogue,
and the two original annotation files that run acquired by pin. It writes
only below --work and --output.

  acquire   fetch the Phrank source and hp.obo by the identities the temporal
            run recorded (needs network)
  run       the execution itself (no network)

A run made with --rehearsal or with --publication is marked as such in every
record it writes and can never stand for the sealed execution.
"""
import argparse
import hashlib
import json
import multiprocessing
import os
import re
import sqlite3
import sys
import tempfile
import time
from collections import Counter, defaultdict
from concurrent.futures import ProcessPoolExecutor, as_completed
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

from common import files
from measurements import Measurement, storage
from phrank import acquisition, configuration, dataset_inspection, dataset_normalization
from phrank import engine as phrank_engine
from phrank import measurement as arm_measurement
from phrank.dataset_normalization.annotations import ENTREZ
from phrank.measurement import native

import source_removal

POLICY = ("Fixed final release under a source-removal intervention. The dataset index is always zero and has no temporal meaning. "
          "One cell per patient and condition.")
CONDITIONS = ("untreated", "removed")
SCIENTIFIC = ("outcome", "correct_gene_rank", "candidate_count", "higher_score_count", "tied_score_count")
CONTEXT_COLUMNS = ("patient_publication_date", "dataset_id", "dataset_date", "disease_ids", "novelty_stratum",
                   "gene_status_at_publication", "association_status_at_publication", "disease_status_at_publication",
                   "novelty_evidence_id", "novelty_basis")
PMID = re.compile(r"[1-9][0-9]*\Z")
INPUTS = ("hp.obo", "genes_to_phenotype.txt", "phenotype.hpoa")
REHEARSAL = "REHEARSAL OR BOUNDED RUN - not the sealed execution; nothing in it is a result"


def require(condition, message):
    if not condition:
        raise ValueError(message)


def sha_json(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True).encode()).hexdigest()


def now():
    return datetime.now(timezone.utc).isoformat()


# ---------------------------------------------------------------- the temporal run's records

def read_clean_run(root, study_date, dataset_id):
    """The final state of the temporal run's Phrank arm, as that run recorded it."""
    directory = Path(root) / study_date.isoformat()
    handle = storage.locate(directory)
    # The arm's own check: complete, no failed cell, exports and database unchanged.
    manifest = storage.verify_complete(handle)
    frozen = manifest["freeze"]["provenance"]
    require(frozen["system"] == "phrank" and frozen["study_date"] == study_date.isoformat() and frozen["python_hash_seed"] == 0,
            "The result directory is not the Phrank arm of this study")
    require(manifest["freeze"]["scope"] == {"snapshots": None, "patients": None}, "The temporal run was a subset run")
    interval = frozen["datasets"]["intervals"][-1]
    require(interval["id"] == dataset_id and all(item["start_inclusive"] <= interval["start_inclusive"] for item in frozen["datasets"]["intervals"]),
            "The plan's release is not the temporal run's final state")
    with closing(sqlite3.connect("file:" + handle.database.as_posix() + "?mode=ro", uri=True)) as connection:
        connection.row_factory = sqlite3.Row
        row = connection.execute("SELECT status FROM datasets WHERE dataset_id=?", (dataset_id,)).fetchone()
        require(row is not None, "The temporal run recorded no status for its final state")
        status = json.loads(row[0])
        cells = {item["patient_id"]: dict(item) for item in connection.execute(
            "SELECT " + ",".join(storage.COLUMNS) + " FROM results WHERE dataset_id=?", (dataset_id,))}
        schedule = {item["patient_id"]: dict(item) for item in connection.execute(
            "SELECT " + ",".join(storage.SCHEDULE_COLUMNS) + " FROM schedule WHERE dataset_id=?", (dataset_id,))}
    require(status.get("normalization") == "passed" and status["inspection"].get("status") == "passed",
            "The temporal run's final state was not normalized and inspected")
    require(cells and set(cells) <= set(schedule), "The temporal run has no usable final-state cells")
    return {"directory": directory, "manifest": manifest, "manifest_identity": files.identity(handle.manifest),
            "provenance": files.read_json(directory / "provenance.json"), "interval": interval, "status": status,
            "cells": cells, "schedule": schedule}


def read_catalogue(clean):
    """The temporal run's patient catalogue, checked against the identity that run recorded."""
    held = clean["provenance"]["prepared_patients"]
    manifest = Path(held["identity"]["path"])
    require(files.digest(manifest) == held["identity"]["sha256"], "The patient catalogue manifest is not the one the temporal run recorded")
    record = files.read_json(manifest)
    require(record == held["record"], "The patient catalogue manifest differs from the temporal run's copy")
    require(files.identity(manifest)["sha256"] == clean["manifest"]["freeze"]["provenance"]["patients"]["sha256"],
            "The patient catalogue is not the one the Phrank arm froze")
    catalogue = Path(record["catalogue"]["path"])
    require(files.digest(catalogue) == record["catalogue"]["sha256"], "The patient catalogue changed")
    with catalogue.open(encoding="utf-8") as stream:
        rows = [json.loads(line) for line in stream]
    return rows, {"manifest_sha256": held["identity"]["sha256"], "catalogue_sha256": record["catalogue"]["sha256"],
                  "rows": len(rows), "counts": record["counts"]}


def population(rows, interval):
    """Every accepted patient becomes one job; the catalogue's exclusions are kept as exclusions."""
    jobs, exclusions, metadata, publications, patients = [], [], [], defaultdict(list), {}
    for patient in rows:
        identifier = patient["patient_id"]
        require(identifier not in patients, "Duplicate patient in the catalogue: " + identifier)
        patients[identifier] = patient
        reason = patient["exclusion"]
        if not reason and not ENTREZ.fullmatch((patient.get("truth") or {}).get("entrez_id") or ""):
            reason = "phrank_truth_entrez_id_missing"
        if reason:
            exclusions.append({"patient_id": identifier, "reason": reason})
            continue
        publication, novelty = patient["publication"], patient["novelty"]
        require(isinstance(publication.get("pmid"), str) and PMID.fullmatch(publication["pmid"]),
                "An accepted patient has no single PubMed identifier: " + identifier)
        # The same fields, built the same way, as the temporal schedule (measurements.planning).
        jobs.append({"patient_id": identifier, "patient_publication_date": publication["date"],
                     "dataset_id": interval["id"], "dataset_date": interval["start_inclusive"], "dataset_index": 0,
                     "disease_ids": ";".join(item["id"] for item in patient["diseases"]),
                     "novelty_stratum": novelty["stratum"], "gene_status_at_publication": novelty["gene_status"],
                     "association_status_at_publication": novelty["association_status"],
                     "disease_status_at_publication": novelty["disease_status"], "novelty_evidence_id": novelty["evidence_id"],
                     "novelty_basis": novelty["basis"]})
        metadata.append({"patient_id": identifier, "publication": publication, "diseases": patient["diseases"], "novelty": novelty})
        publications["PMID:" + publication["pmid"]].append(identifier)
    require(jobs, "The catalogue holds no accepted patient")
    return {"jobs": jobs, "exclusions": exclusions, "patient_metadata": metadata, "policy": POLICY}, dict(publications), patients


# ---------------------------------------------------------------- inputs

def obo_location(work, interval):
    resource = interval["resources"]["hp.obo"]
    return Path(work) / "phrank" / "downloads" / hashlib.sha256(resource["url"].encode()).hexdigest() / resource["name"]


def acquire(arguments, settings, clean):
    """Fetch the engine source and hp.obo from the locations, and to the identities, the temporal run recorded."""
    resources = files.read_json(settings["resources"])
    handle = phrank_engine.initialize(settings["study_date"], Path(arguments.work) / "phrank", resources)
    resource = clean["interval"]["resources"]["hp.obo"]
    path = acquisition.obtain(resource, Path(arguments.work) / "phrank" / "downloads")
    require(Path(path) == obo_location(arguments.work, clean["interval"]), "Unexpected location of the acquired ontology")
    record = {"acquired_utc": now(), "engine": files.read_json(handle.manifest),
              "hp.obo": {"url": resource["url"], "sha256": files.digest(path), "bytes": Path(path).stat().st_size}}
    files.write_json(Path(arguments.work) / "acquisition.json", record)
    print(json.dumps({"status": "acquired", "engine_version": handle.version, "hp.obo_sha256": record["hp.obo"]["sha256"]}))
    return 0


def gather_inputs(arguments, settings, clean, plan):
    """Check every input against a recorded identity and copy the three files to a local directory.

    The copies carry no download receipt, so the normalizer hashes them in full
    each time it reads them and nothing is ever written beside an input.
    """
    recorded = clean["status"]["provenance"]["sources"]
    expected = {"hp.obo": recorded["hp.obo"]["sha256"],
                "genes_to_phenotype.txt": plan["release"]["files"]["genes_to_phenotype.txt"],
                "phenotype.hpoa": plan["release"]["files"]["phenotype.hpoa"]}
    require(recorded["genes_to_phenotype.txt"]["sha256"] == expected["genes_to_phenotype.txt"],
            "The plan's gene annotation file is not the one the temporal run consumed at its final state")
    sources = {"hp.obo": obo_location(arguments.work, clean["interval"]),
               "genes_to_phenotype.txt": Path(arguments.proof_inputs) / "hpo" / "genes_to_phenotype.txt",
               "phenotype.hpoa": Path(arguments.proof_inputs) / "hpo" / "phenotype.hpoa"}
    local = Path(tempfile.mkdtemp(prefix="fairbench-removal-inputs-"))
    identities = {}
    for name in INPUTS:
        require(sources[name].is_file(), "Missing input: " + str(sources[name]))
        files.copy_atomic(sources[name], local / name, expected_sha256=expected[name])
        identities[name] = {"sha256": expected[name], "bytes": (local / name).stat().st_size}
    resources = files.read_json(settings["resources"])
    handle = phrank_engine.initialize(settings["study_date"], Path(arguments.work) / "phrank", resources)
    engine_record = files.read_json(handle.manifest)
    held = clean["manifest"]["freeze"]["provenance"]["engine"]
    require(engine_record["resource"] == held["resource"] and engine_record["files"] == held["files"]
            and engine_record["archive"]["sha256"] == held["archive"]["sha256"] and engine_record["source_modified"] is False,
            "The Phrank source is not the one the temporal run used")
    identities["engine"] = {"version": handle.version, "archive_sha256": engine_record["archive"]["sha256"], "files": engine_record["files"]}
    return local, handle, identities


# ---------------------------------------------------------------- one task in a worker process

CONTEXT = None


def _initialize(context):
    global CONTEXT
    CONTEXT = context


def _evaluate(task):
    """Build one model and measure the task's patients with the arm's own measurement.

    kind "publication": the preserved filter for that publication, then the
    arm's normalizer on the filtered file. kind "untreated": the arm's
    normalizer on the release as published. Any error in building or inspecting
    the model is raised: it stops the execution instead of being scored.
    """
    started, cpu = time.perf_counter(), time.process_time()
    inputs = CONTEXT["inputs"]
    with tempfile.TemporaryDirectory(prefix="fairbench-removal-task-") as name:
        directory = Path(name)
        intervention, genes = None, inputs / "genes_to_phenotype.txt"
        if task["kind"] == "publication":
            intervention = source_removal.prepare(inputs / "phenotype.hpoa", directory / "control", [task["label"]], genes_source=genes)
            genes = directory / "control" / "genes_to_phenotype.txt"
        snapshot = dataset_normalization.normalize(CONTEXT["interval"], {"hp.obo": inputs / "hp.obo", "genes_to_phenotype.txt": genes},
                                                   directory / "normalized")
        normalized = {"dag": files.digest(snapshot.dag), "annotations": files.digest(snapshot.annotations)}
        # The arm's measurement saves into a store of the arm's format; give it a scratch one.
        scratch = storage.initialize(directory / "cells", {"jobs": task["jobs"], "exclusions": [], "patient_metadata": [], "policy": POLICY},
                                     {"scratch": task["label"]})
        with native.session(CONTEXT["engine"], snapshot) as model:
            inspection, reference = dataset_inspection.inspect(snapshot, model)
            for job in task["jobs"]:
                arm_measurement._measure(job, task["patients"][job["patient_id"]], snapshot, model, reference, scratch)
        with closing(sqlite3.connect(scratch.database)) as connection:
            connection.row_factory = sqlite3.Row
            cells = [{"measurement": {column: row[column] for column in storage.MEASUREMENT_COLUMNS},
                      "diagnostics": json.loads(row["diagnostics"])}
                     for row in connection.execute("SELECT * FROM results ORDER BY patient_id")]
        require([cell["measurement"]["patient_id"] for cell in cells] == sorted(job["patient_id"] for job in task["jobs"]),
                "A task did not return exactly its patients")
        return {"kind": task["kind"], "label": task["label"], "cells": cells, "intervention": intervention, "normalized": normalized,
                "annotations": snapshot.provenance["annotations"], "inspection": inspection,
                "elapsed_seconds": time.perf_counter() - started, "cpu_seconds": time.process_time() - cpu}


# ---------------------------------------------------------------- the execution

def freeze(output, identity):
    path = Path(output) / "removal-freeze.json"
    if path.exists():
        record = files.read_json(path)
        require(record["identity"] == identity, "This output directory was frozen for another plan, input or code; use a new directory")
        return record
    record = {"identity": identity, "frozen_utc": now(), "status": "frozen_before_removal_scoring",
              "prior_exploratory_results_exist": True, "independent_confirmatory_sample": False}
    files.write_json(path, record)
    return record


def intervention_record(output, result, patients, untreated_annotations):
    """One deterministic record per publication; a repeated evaluation must reproduce it exactly."""
    report = result["intervention"]
    require(report["target_references"] == [result["label"]], "The filter reported another target")
    record = {"publication": result["label"], "patients": sorted(patients), "filter": report, "normalized": result["normalized"],
              "annotations": result["annotations"], "inspection": result["inspection"],
              "model_changed": result["normalized"]["annotations"] != untreated_annotations}
    path = Path(output) / "interventions" / (result["label"].replace(":", "_") + ".json")
    if path.exists():
        require(files.read_json(path) == json.loads(json.dumps(record)), "A repeated intervention differs from its first record: " + result["label"])
    else:
        files.write_json(path, record)
    return record


def save_cells(handle, result):
    for cell in result["cells"]:
        storage.save(handle, Measurement(**cell["measurement"]), cell["diagnostics"])


def stored_cells(handle, dataset_id):
    with closing(sqlite3.connect(handle.database)) as connection:
        connection.row_factory = sqlite3.Row
        return {row["patient_id"]: dict(row) for row in connection.execute(
            "SELECT " + ",".join(storage.COLUMNS) + ",diagnostics FROM results WHERE dataset_id=?", (dataset_id,))}


def differences(ours, theirs, columns):
    return sorted(patient for patient in set(ours) & set(theirs) if any(ours[patient][name] != theirs[patient][name] for name in columns))


def run(arguments, settings, clean, plan):
    require(os.environ.get("PYTHONHASHSEED") == "0", "Start with PYTHONHASHSEED=0, as the temporal run did, for deterministic native scoring")
    output = Path(arguments.output)
    output.mkdir(parents=True, exist_ok=True)
    sealed = not arguments.rehearsal and not arguments.publication
    dataset_id = plan["release"]["dataset_id"]
    gates = {}

    def gate(name, passed, detail, *, rehearsal_may_differ=False):
        status = "passed" if passed else ("differs_in_rehearsal" if rehearsal_may_differ and arguments.rehearsal else "failed")
        gates[name] = {"status": status, "detail": detail}
        print("gate %-34s %s  %s" % (name, status, json.dumps(detail)[:300]), flush=True)
        require(status != "failed", "Gate failed: " + name + ": " + json.dumps(detail)[:2000])

    # Phase 1: identities. Nothing is scored before the freeze is written.
    require(files.digest(HERE / "source_removal.py") == plan["operation"]["filter_sha256"], "The filter is not the preserved implementation")
    implementation = arm_measurement.implementation()
    held = clean["manifest"]["freeze"]["provenance"]["implementation"]
    changed = sorted(name for name in set(implementation) | set(held) if implementation.get(name) != held.get(name))
    gate("implementation", not changed, {"files": len(implementation), "differing": changed[:12], "differing_count": len(changed)},
         rehearsal_may_differ=True)
    rows, catalogue = read_catalogue(clean)
    study, publications, patients = population(rows, clean["interval"])
    local, engine, inputs = gather_inputs(arguments, settings, clean, plan)
    clean_freeze = None
    if arguments.clean_freeze:
        clean_freeze = files.read_json(arguments.clean_freeze)
        require(clean_freeze["status"] == "frozen_before_native_rerun", "Unexpected freeze record of the temporal run")
    require(sealed is False or clean_freeze is not None, "The sealed execution needs the temporal run's freeze record")
    selected = sorted(publications) if not arguments.publication else sorted(set(arguments.publication))
    require(set(selected) <= set(publications), "Unknown publication selected")
    scope = None if not arguments.publication else {"publications": selected}
    chosen = None if scope is None else sorted(patient for label in selected for patient in publications[label])
    identity = {"plan_sha256": files.digest(arguments.plan), "mode": "sealed" if sealed else REHEARSAL, "scope": scope,
                "code": {name: files.digest(HERE / name) for name in ("phrank_removal.py", "source_removal.py")},
                "arm_implementation_sha256": sha_json(implementation),
                "temporal_run": {"phrank_manifest_sha256": clean["manifest_identity"]["sha256"],
                                 "records_sha256": clean["manifest"]["records"]["sha256"],
                                 "freeze": clean_freeze["identity"] if clean_freeze else None},
                "catalogue": {key: catalogue[key] for key in ("manifest_sha256", "catalogue_sha256")},
                "inputs": inputs, "python": sys.version, "python_hash_seed": 0}
    frozen = freeze(output, identity)
    print("frozen %s | mode %s | patients %d | publications %d of %d" % (
        frozen["frozen_utc"], identity["mode"], len(chosen) if chosen is not None else len(study["jobs"]), len(selected), len(publications)), flush=True)

    # Phase 2: the two stores, in the arm's schema, bound to the freeze.
    handles = {}
    for condition in CONDITIONS:
        provenance = {"system": "phrank", "experiment": "source_removal", "condition": condition, "mode": identity["mode"],
                      "freeze_sha256": sha_json(identity), "release": plan["release"]["hpo_release"]}
        handles[condition] = storage.initialize(output / condition, study, provenance, patient_ids=chosen)

    # Phase 3: the release as published must normalize to the files the temporal run recorded.
    with tempfile.TemporaryDirectory(prefix="fairbench-removal-untreated-") as name:
        snapshot = dataset_normalization.normalize(clean["interval"], {"hp.obo": local / "hp.obo",
                                                                       "genes_to_phenotype.txt": local / "genes_to_phenotype.txt"}, Path(name))
        untreated = {"dag": files.digest(snapshot.dag), "annotations": files.digest(snapshot.annotations)}
        untreated_report = snapshot.provenance["annotations"]
    recorded = clean["status"]["provenance"]
    gate("untreated_normalization", untreated == {key: recorded["outputs"][key]["sha256"] for key in untreated}
         and untreated_report == recorded["annotations"], {"normalized": untreated, "source_rows": untreated_report["source_rows"]})

    context = {"inputs": local, "interval": clean["interval"], "engine": engine}
    progress = {"started_utc": now(), "mode": identity["mode"]}

    def execute(tasks, consume, phase):
        total, done, begun = len(tasks), 0, time.perf_counter()
        if not tasks:
            return
        with ProcessPoolExecutor(max_workers=arguments.workers, mp_context=multiprocessing.get_context("spawn"),
                                 initializer=_initialize, initargs=(context,)) as pool:
            futures = [pool.submit(_evaluate, task) for task in tasks]
            try:
                for future in as_completed(futures):
                    consume(future.result())
                    done += 1
                    progress.update(phase=phase, completed=done, total=total, elapsed_seconds=time.perf_counter() - begun, updated_utc=now())
                    files.write_json(output / "status.json", progress)
                    if done == total or done % 25 == 0:
                        print("%s %d/%d  %.0f s" % (phase, done, total, time.perf_counter() - begun), flush=True)
            except BaseException:
                pool.shutdown(wait=False, cancel_futures=True)
                raise

    # Phase 4: untreated, in chunks that share one model.
    pending = storage.pending(handles["untreated"], dataset_id)
    chunks = [pending[index:index + arguments.chunk] for index in range(0, len(pending), arguments.chunk)]
    tasks = [{"kind": "untreated", "label": "untreated-%04d" % number, "jobs": chunk,
              "patients": {job["patient_id"]: patients[job["patient_id"]] for job in chunk}} for number, chunk in enumerate(chunks)]

    def consume_untreated(result):
        require(result["normalized"] == untreated, "A worker normalized the published release to different files")
        save_cells(handles["untreated"], result)

    execute(tasks, consume_untreated, "untreated")
    ours = stored_cells(handles["untreated"], dataset_id)
    cohort = sorted(set(ours) & set(clean["cells"]))
    absent = sorted(set(clean["cells"]) - set(ours)) if chosen is None else []
    gate("matched_cohort_present", not absent and (chosen is not None or len(cohort) == len(clean["cells"])),
         {"temporal_final_cells": len(clean["cells"]), "evaluated_here": len(cohort), "absent": absent[:10], "absent_count": len(absent)},
         rehearsal_may_differ=True)
    jobs = {job["patient_id"]: job for job in study["jobs"]}
    moved = sorted(patient for patient in cohort if any(jobs[patient][name] != clean["schedule"][patient][name] for name in CONTEXT_COLUMNS))
    gate("matched_cohort_metadata", not moved, {"compared": len(cohort), "differing": moved[:10], "differing_count": len(moved)},
         rehearsal_may_differ=True)
    unequal = differences(ours, clean["cells"], SCIENTIFIC)
    gate("untreated_equals_temporal_run", not unequal, {"compared": len(cohort), "differing": unequal[:10], "differing_count": len(unequal)})

    # Phase 5: one model per publication.
    grouped = defaultdict(list)
    for job in storage.pending(handles["removed"], dataset_id):
        grouped["PMID:" + patients[job["patient_id"]]["publication"]["pmid"]].append(job)
    # Largest publications first, so that the long tasks are not left to the end.
    tasks = [{"kind": "publication", "label": label, "jobs": grouped[label],
              "patients": {job["patient_id"]: patients[job["patient_id"]] for job in grouped[label]}}
             for label in sorted(grouped, key=lambda label: (-len(grouped[label]), label))]

    def consume_publication(result):
        intervention_record(output, result, publications[result["label"]], untreated["annotations"])
        save_cells(handles["removed"], result)

    execute(tasks, consume_publication, "removed")

    # Phase 6: close the stores and check what was produced.
    removed = stored_cells(handles["removed"], dataset_id)
    records = {}
    for label in selected:
        path = output / "interventions" / (label.replace(":", "_") + ".json")
        require(path.is_file(), "No intervention record for " + label)
        records[label] = files.read_json(path)
    # Phrank reads the distinct (term, gene) pairs: a removed row whose pair another row still carries
    # leaves the model as published, so fewer models change than publications lose a row.
    summary = {"publications": len(records), "models_changed": sum(record["model_changed"] for record in records.values()),
               "publications_with_gene_rows_removed": sum(record["filter"]["genes"]["counts"].get("source_exclusive_rows_removed", 0) > 0
                                                          for record in records.values()),
               "gene_rows_removed": sum(record["filter"]["genes"]["counts"].get("source_exclusive_rows_removed", 0) for record in records.values()),
               "assertions_removed": sum(record["filter"]["hpoa"]["counts"]["positive_assertions_all_support_removed"] for record in records.values())}
    for condition, cells in (("untreated", ours), ("removed", removed)):
        summary[condition] = dict(Counter(cell["outcome"] for cell in cells.values()))
    expected_patients = set(chosen) if chosen is not None else set(jobs)
    gate("every_patient_evaluated_twice", set(ours) == expected_patients == set(removed)
         and not any(cell["outcome"] == "failed" for cell in [*ours.values(), *removed.values()]),
         {"patients": len(expected_patients), "untreated": summary["untreated"], "removed": summary["removed"]})
    hpoa_rows, problems = set(), []
    for label, record in records.items():
        counts, gene = record["filter"]["hpoa"]["counts"], record["filter"]["genes"]["counts"]
        hpoa_rows.add(sum(counts.get(key, 0) for key in ("source_exclusive_removed", "other_publication_support_retained", "unknown_support_retained")))
        kept = gene.get("supported_rows_retained", 0) + gene.get("unmatched_provenance_retained", 0)
        taken = gene.get("source_exclusive_rows_removed", 0)
        if (kept + taken != untreated_report["source_rows"] or record["annotations"]["source_rows"] != kept
                or record["filter"]["hpoa"]["input_sha256"] != inputs["phenotype.hpoa"]["sha256"]
                or record["filter"]["genes"]["input_sha256"] != inputs["genes_to_phenotype.txt"]["sha256"]
                or (taken == 0) != (record["filter"]["genes"]["output_sha256"] == inputs["genes_to_phenotype.txt"]["sha256"])
                or (taken == 0 and record["model_changed"]) or record["inspection"].get("status") != "passed"
                or sorted(record["patients"]) != sorted(publications[label])):
            problems.append(label)
    gate("filter_counts_recombine", not problems and len(hpoa_rows) == 1,
         {"publications": len(records), "annotation_rows": sorted(hpoa_rows), "gene_rows": untreated_report["source_rows"], "problems": problems[:10]})
    unvalidated = sorted(patient for cells in (ours, removed) for patient, cell in cells.items()
                         if cell["outcome"] == "ranked" and json.loads(cell["diagnostics"]).get("score_validation", {}).get("status") != "passed")
    gate("scores_rederived", not unvalidated, {"ranked_cells": sum(cell["outcome"] == "ranked" for cell in [*ours.values(), *removed.values()]),
                                              "not_validated": unvalidated[:10]})
    same_model = {patient for label, record in records.items() if not record["model_changed"] for patient in record["patients"]}
    drifted = sorted(patient for patient in same_model if any(removed[patient][name] != ours[patient][name] for name in SCIENTIFIC))
    gate("unchanged_model_equals_untreated", not drifted, {"patients": len(same_model), "differing": drifted[:10]})

    for condition in CONDITIONS:
        storage.dataset_status(handles[condition], dataset_id, {
            "normalization": "passed", "condition": condition, "untreated_normalized": untreated,
            "publication_models": len(records) if condition == "removed" else None, "mode": identity["mode"]})
        storage.finish(handles[condition])
        storage.verify_complete(handles[condition])
    execution = {"status": "sealed_execution_complete" if sealed else "rehearsal_complete", "mode": identity["mode"],
                 "freeze_sha256": sha_json(identity), "frozen_utc": frozen["frozen_utc"], "completed_utc": now(),
                 "dataset_id": dataset_id, "summary": summary, "matched_cohort_patients": len(cohort), "gates": gates,
                 "stores": {condition: files.read_json(handles[condition].manifest)["records"] for condition in CONDITIONS},
                 "note": "Verification by removal_verify.py is a separate step and has its own record."}
    files.write_json(output / "execution.json", execution)
    for path in local.iterdir():
        files.delete_file(path)
    local.rmdir()
    print(json.dumps({"status": execution["status"], "summary": summary}, indent=2), flush=True)
    return 0


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("action", choices=("acquire", "run"))
    parser.add_argument("--clean-run", type=Path, default=Path("/app/results/phrank"),
                        help="The temporal run's Phrank result directory, mounted read-only where the arm had it.")
    parser.add_argument("--clean-freeze", type=Path, help="The temporal run's rerun-freeze.json; required for the sealed execution.")
    parser.add_argument("--proof-inputs", type=Path, default=Path("/proof-inputs"),
                        help="The temporal run's acquired original annotation files (hpo/phenotype.hpoa, hpo/genes_to_phenotype.txt).")
    parser.add_argument("--work", type=Path, default=Path("/proof-work"))
    parser.add_argument("--output", type=Path, default=Path("/output"))
    parser.add_argument("--plan", type=Path, default=HERE / "removal-plan.json")
    parser.add_argument("--workers", type=int, default=min(8, os.cpu_count() or 1))
    parser.add_argument("--chunk", type=int, default=150, help="Patients per untreated task.")
    parser.add_argument("--rehearsal", action="store_true", help="Stand-in inputs are in use; identity gates are recorded, not enforced.")
    parser.add_argument("--publication", action="append", help="Bounded run: only these publications (PMID:n). Never the sealed execution.")
    arguments = parser.parse_args(argv)
    require(1 <= arguments.workers <= 64 and 1 <= arguments.chunk <= 2000, "Invalid worker or chunk count")
    plan = files.read_json(arguments.plan)
    require(plan["schema"] == 1 and plan["system"] == "phrank", "Unsupported plan")
    settings = configuration.read_settings()
    clean = read_clean_run(arguments.clean_run, settings["study_date"], plan["release"]["dataset_id"])
    require(clean["interval"]["release"] == plan["release"]["hpo_release"], "The plan names another release than the temporal run's final state")
    if arguments.action == "acquire":
        return acquire(arguments, settings, clean)
    return run(arguments, settings, clean, plan)


if __name__ == "__main__":
    sys.exit(main())
