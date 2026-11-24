"""Transactional compact records; resumable cells and an explicit results handle."""

import csv
import hashlib
import json
import sqlite3
from contextlib import closing
from dataclasses import asdict, fields
from pathlib import Path

from common import files
from . import analysis, metrics
from .models import Measurement, ResultsHandle


MEASUREMENT_COLUMNS = [field.name for field in fields(Measurement)]
COLUMNS = [*MEASUREMENT_COLUMNS, *metrics.CREDIT_COLUMNS]
SCHEDULE_COLUMNS = [name for name in MEASUREMENT_COLUMNS
                    if name not in ("correct_gene_rank", "candidate_count", "outcome", "higher_score_count", "tied_score_count")]


def locate(directory):
    directory = Path(directory).resolve()

    return ResultsHandle(directory, directory / "manifest.json", directory / "results.sqlite",
                         directory / "records.csv", directory / "exclusions.csv", directory / "schema.json")


def initialize(directory, plan, provenance, *, snapshot_ids=None, patient_ids=None):
    directory = Path(directory).resolve()
    directory.mkdir(parents=True, exist_ok=True)
    handle = locate(directory)
    selected = [job for job in plan["jobs"] if (snapshot_ids is None or job["dataset_id"] in snapshot_ids)
                and (patient_ids is None or job["patient_id"] in patient_ids)]
    exclusions = [row for row in plan["exclusions"] if patient_ids is None or row["patient_id"] in patient_ids]
    patients = {job["patient_id"] for job in selected}
    metadata = [row for row in plan["patient_metadata"] if row["patient_id"] in patients]
    frozen = {"schema": 4, "scoring_rule": metrics.RULE, "provenance": provenance, "policy": plan["policy"],
              "scope": {"snapshots": sorted(snapshot_ids) if snapshot_ids is not None else None,
                        "patients": sorted(patient_ids) if patient_ids is not None else None},
              "planned_cells": len(selected), "excluded_patients": len(exclusions),
              "plan_sha256": hashlib.sha256(json.dumps({"jobs": selected, "exclusions": exclusions,
                                                        "patient_metadata": metadata}, sort_keys=True).encode()).hexdigest()}
    signature = hashlib.sha256(json.dumps(frozen, sort_keys=True).encode()).hexdigest()

    # Review note: Resume only the same scientific experiment
    # The identity covers the planned cells, patient metadata, endpoint policy
    # and implementation provenance. Reusing a directory is not permission to
    # append changed-code or changed-cohort results to an earlier experiment.
    if handle.manifest.exists() and files.read_json(handle.manifest)["freeze"] != frozen:
        raise ValueError("Results directory belongs to a different frozen study or test scope")

    with closing(sqlite3.connect(handle.database)) as connection, connection:
        connection.executescript("""
            CREATE TABLE IF NOT EXISTS metadata (key TEXT PRIMARY KEY, value TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS schedule (
                patient_id TEXT, patient_publication_date TEXT, dataset_index INTEGER,
                dataset_id TEXT, dataset_date TEXT, disease_ids TEXT NOT NULL, novelty_stratum TEXT NOT NULL,
                gene_status_at_publication TEXT NOT NULL, association_status_at_publication TEXT NOT NULL,
                disease_status_at_publication TEXT NOT NULL, novelty_evidence_id TEXT NOT NULL, novelty_basis TEXT NOT NULL,
                PRIMARY KEY (patient_id, dataset_id));
            CREATE TABLE IF NOT EXISTS results (
                patient_id TEXT, patient_publication_date TEXT, dataset_index INTEGER,
                dataset_id TEXT, dataset_date TEXT, correct_gene_rank INTEGER,
                candidate_count INTEGER, outcome TEXT NOT NULL, disease_ids TEXT NOT NULL, novelty_stratum TEXT NOT NULL,
                gene_status_at_publication TEXT NOT NULL, association_status_at_publication TEXT NOT NULL,
                disease_status_at_publication TEXT NOT NULL, novelty_evidence_id TEXT NOT NULL,
                novelty_basis TEXT NOT NULL, diagnostics TEXT NOT NULL,
                higher_score_count INTEGER, tied_score_count INTEGER,
                top1_credit REAL, top3_credit REAL, top10_credit REAL,
                PRIMARY KEY (patient_id, dataset_id));
            CREATE TABLE IF NOT EXISTS exclusions (patient_id TEXT PRIMARY KEY, reason TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS datasets (dataset_id TEXT PRIMARY KEY, status TEXT NOT NULL);
        """)
        existing = connection.execute("SELECT value FROM metadata WHERE key='signature'").fetchone()

        if existing and existing[0] != signature:
            raise ValueError("Results database belongs to a different frozen plan")

        connection.execute("INSERT OR IGNORE INTO metadata VALUES ('signature', ?)", (signature,))
        columns = ",".join(SCHEDULE_COLUMNS)
        placeholders = ",".join(":" + name for name in SCHEDULE_COLUMNS)
        connection.executemany(f"INSERT OR IGNORE INTO schedule ({columns}) VALUES ({placeholders})", selected)
        connection.executemany("INSERT OR IGNORE INTO exclusions VALUES (:patient_id, :reason)", exclusions)

    files.write_json(handle.schema, {"columns": COLUMNS, "primary_key": ["patient_id", "dataset_id"],
                                    "outcomes": ["ranked", "not_ranked", "failed"],
                                    "rank_rule": "Best position in the tie group: 1 + higher_score_count. Do not threshold this rank to calculate accuracy.",
                                    "tie_rule": metrics.RULE,
                                    "credit_rule": "min(1, max(0, (k - higher_score_count) / tied_score_count)); absent gene = 0; execution error = null.",
                                    "tie_counts": "Native output precision, without additional rounding; tied_score_count includes the causal gene.",
                                    "accuracy": "100 times the mean fractional credit. accuracy.csv pairs each later snapshot with the same patients' baselines; best/worst are sensitivity analyses.",
                                    "nulls": "Blank rank means absent or failed; blank candidate count means failed.",
                                    "novelty": "Fixed at patient publication; unresolved is not a new disease. See patient_metadata.json.",
                                    "novelty_basis": "curated_evidence, cohort_first_observed (a proxy), or unresolved; per-attribute bases are retained in patient_metadata.json.",
                                    "dataset_index": plan["policy"]})

    if not handle.manifest.exists():
        files.write_json(handle.manifest, {"freeze": frozen, "status": "prepared"})

    metadata_path = handle.directory / "patient_metadata.json"

    if metadata_path.exists() and files.read_json(metadata_path) != metadata:
        raise ValueError("Frozen patient metadata changed")

    files.write_json(metadata_path, metadata)

    return handle


def pending(handle, dataset_id):
    with closing(sqlite3.connect(handle.database)) as connection:
        connection.row_factory = sqlite3.Row
        rows = connection.execute("""
            SELECT s.* FROM schedule s
            LEFT JOIN results r USING (patient_id, dataset_id)
            LEFT JOIN exclusions e USING (patient_id)
            WHERE s.dataset_id=? AND e.patient_id IS NULL AND (r.outcome IS NULL OR r.outcome='failed')
            ORDER BY s.patient_id
        """, (dataset_id,)).fetchall()

    return [dict(row) for row in rows]


def save(handle, measurement, diagnostics):
    values = {**asdict(measurement), **metrics.credits(measurement)}
    values["diagnostics"] = json.dumps(diagnostics, sort_keys=True)

    with closing(sqlite3.connect(handle.database)) as connection, connection:
        connection.execute("BEGIN IMMEDIATE")
        if connection.execute("SELECT 1 FROM exclusions WHERE patient_id=?", (measurement.patient_id,)).fetchone():
            raise ValueError("An excluded patient cannot receive a measurement")

        job = connection.execute("SELECT " + ",".join(SCHEDULE_COLUMNS) + " FROM schedule WHERE patient_id=? AND dataset_id=?",
                                 (measurement.patient_id, measurement.dataset_id)).fetchone()

        if job != tuple(values[name] for name in SCHEDULE_COLUMNS):
            raise ValueError("Measurement does not belong to the frozen schedule")

        existing = connection.execute("SELECT outcome FROM results WHERE patient_id=? AND dataset_id=?",
                                      (measurement.patient_id, measurement.dataset_id)).fetchone()

        if existing and existing[0] != "failed":
            raise ValueError("A completed scientific result is immutable")

        columns = ",".join([*COLUMNS, "diagnostics"])
        placeholders = ",".join(":" + name for name in [*COLUMNS, "diagnostics"])
        connection.execute(f"INSERT OR REPLACE INTO results ({columns}) VALUES ({placeholders})", values)


def exclude(handle, patient_id, reason):
    with closing(sqlite3.connect(handle.database)) as connection, connection:
        connection.execute("BEGIN IMMEDIATE")
        if connection.execute("SELECT 1 FROM results WHERE patient_id=? LIMIT 1", (patient_id,)).fetchone():
            raise ValueError("A patient with recorded results cannot be excluded")

        connection.execute("INSERT OR REPLACE INTO exclusions VALUES (?, ?)", (patient_id, reason))


def dataset_status(handle, dataset_id, status):
    with closing(sqlite3.connect(handle.database)) as connection, connection:
        connection.execute("INSERT OR REPLACE INTO datasets VALUES (?, ?)", (dataset_id, json.dumps(status, sort_keys=True)))


def finish(handle):
    with closing(sqlite3.connect(handle.database)) as connection:
        _validate_exclusions(connection)
        connection.row_factory = sqlite3.Row
        records = connection.execute("SELECT " + ",".join(COLUMNS) + " FROM results ORDER BY patient_id,dataset_index").fetchall()
        exclusions = connection.execute("SELECT patient_id,reason FROM exclusions ORDER BY patient_id").fetchall()
        pending_count = connection.execute("""
            SELECT count(*) FROM schedule s LEFT JOIN results r USING(patient_id,dataset_id)
            LEFT JOIN exclusions e USING(patient_id)
            WHERE e.patient_id IS NULL AND r.patient_id IS NULL
        """).fetchone()[0]
        failed = connection.execute("SELECT count(*) FROM results WHERE outcome='failed'").fetchone()[0]

    _csv(handle.records, COLUMNS, records)
    _csv(handle.exclusions, ("patient_id", "reason"), exclusions)
    measurements = [Measurement(**{name: row[name] for name in MEASUREMENT_COLUMNS}) for row in records]
    accuracy = handle.directory / "accuracy.csv"
    summaries = analysis.summarize(measurements)
    _csv(accuracy, analysis.COLUMNS, ([row[name] for name in analysis.COLUMNS] for row in summaries))
    manifest = files.read_json(handle.manifest)
    manifest.update(status="complete" if not pending_count and not failed else "incomplete",
                    recorded_cells=len(records), pending_cells=pending_count, failed_cells=failed,
                    excluded_patients=len(exclusions), records=files.identity(handle.records),
                    exclusions=files.identity(handle.exclusions),
                    accuracy=files.identity(accuracy), scoring_rule=metrics.RULE,
                    record_schema=files.identity(handle.schema),
                    patient_metadata=files.identity(handle.directory / "patient_metadata.json"))
    files.write_json(handle.manifest, manifest)

    return handle


def verify_complete(handle):
    manifest = files.read_json(handle.manifest)

    if manifest.get("status") != "complete" or manifest.get("failed_cells") or manifest.get("pending_cells"):
        raise ValueError("Measurements are incomplete; acquired data must remain available for resume")

    for name in ("records", "exclusions"):
        if files.identity(getattr(handle, name)) != manifest[name]:
            raise ValueError("Completed result export changed: " + name)

    if files.identity(handle.directory / "patient_metadata.json") != manifest["patient_metadata"]:
        raise ValueError("Completed patient metadata changed")

    if manifest.get("scoring_rule") != metrics.RULE or files.identity(handle.directory / "accuracy.csv") != manifest.get("accuracy"):
        raise ValueError("Completed accuracy export or scoring rule changed")

    if files.identity(handle.schema) != manifest.get("record_schema"):
        raise ValueError("Completed result schema changed")

    with closing(sqlite3.connect(handle.database)) as connection:
        _validate_exclusions(connection)
        if connection.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
            raise ValueError("Results database failed its integrity check")

        unfinished = connection.execute("""
            SELECT count(*) FROM schedule s LEFT JOIN results r USING(patient_id,dataset_id)
            LEFT JOIN exclusions e USING(patient_id)
            WHERE e.patient_id IS NULL AND (r.outcome IS NULL OR r.outcome='failed')
        """).fetchone()[0]
        count = connection.execute("SELECT count(*) FROM results").fetchone()[0]

    if unfinished or count != manifest["recorded_cells"]:
        raise ValueError("Results database disagrees with its completed manifest")

    return manifest


def _validate_exclusions(connection):
    if connection.execute("SELECT 1 FROM results JOIN exclusions USING(patient_id) LIMIT 1").fetchone():
        raise ValueError("Excluded patients have recorded results")


def _csv(path, columns, rows):
    with files.atomic_file(path) as temporary, temporary.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.writer(stream)
        writer.writerow(columns)
        writer.writerows(rows)
