"""Run original patients in their historical states with the original endpoint."""

from collections import defaultdict
import json

from common import files

from .. import acquisition
from ..engine import native, projection
from ..measurement import ranking
from . import baseline, recovery, snapshots


def run(settings, study, engine, plan, *, saved=()):
    grouped = defaultdict(list)
    records = list(saved)
    completed = {row["patient_id"] for row in records}

    for job in plan["jobs"]:
        if job["patient"]["patient_id"] not in completed:
            grouped[job["state"]["id"]].append(job)

    if not grouped:
        _save(study.directory / "measurements.jsonl", records)
        return records

    root = settings.directories.system / "fairbench-work"

    # Patient bytes are recovered from the verified original evidence, not a shared cohort.
    with acquisition.workspace(root, "patients-") as work:
        patients = baseline.extract(settings.directories.results,
                                    [job["patient"] for jobs in grouped.values() for job in jobs], work)

        groups = sorted(grouped.items())

        for position, (identifier, jobs) in enumerate(groups):
            pending = [remaining[0]["state"] for _, remaining in groups[position + 1:]]

            with snapshots.prepared(jobs[0]["state"], engine, settings, study, pending=pending) as (runtime, workspace):
                for start in range(0, len(jobs), 64):
                    batch = jobs[start:start + 64]
                    identifiers = [job["patient"]["patient_id"] for job in batch]
                    log = study.directory / "native" / identifier / (f"batch-{start // 64:04d}.log")

                    with native.evaluate(runtime, patients, identifiers, workspace["work"] / "patients", study.reporter, log) as (paths, receipt):
                        for job in batch:
                            path = paths[job["patient"]["patient_id"]]
                            records.append(record(job, path))
                            files.delete_files([path])

                    _save(study.directory / "measurements.jsonl", records)

    return records


def record(job, path):
    document = files.read_json(path)
    output_hash = projection.native_digest(document)
    rows = ranking.native(document)
    case, original, state = job["patient"], job["original"], job["state"]
    rank = ranking.truth(case, rows)
    return {"patient_id": case["patient_id"], "input_sha256": case["input_sha256"],
            "publication_lower": job["publication_lower"], "publication_upper": job["publication_upper"],
            "causal_genes": case["genes"], "snapshot_id": state["id"],
            "phenotype_release": state["phenotype"]["release"], "hg19_release": state["genome"]["release"],
            "phenotype_available_by": state["phenotype"]["available_by"], "hg19_available_by": state["genome"]["available_by"],
            "original_rank": original["published_rank"], "replayed_original_rank": original["native_rank"],
            "fairbench_rank": rank, "original_candidates": original["published_candidates"],
            "fairbench_candidates": len(rows), "fairbench_causal_gene_absent": rank is None,
            "native_output_sha256": output_hash, "original_output_sha256": original["native_output_sha256"],
            "scoring": "original_pheval_round_4_decimals_worst_tie_gene_identifier_or_symbol"}


def _save(destination, records):
    # The single atomic checkpoint is authoritative if export is interrupted.
    recovery.save(destination.parent, records)

    with files.atomic_file(destination) as temporary:
        with temporary.open("w", encoding="utf-8", newline="\n") as output:
            for row in records:
                output.write(json.dumps(row, sort_keys=True) + "\n")
