"""
Unit: original_benchmarks.exomiser.reference
Layer: Subsystem
Purpose: Recover deposited original rankings and independently recalculate counts.
Contract: Read only the declared phenotype-only arm; reject missing, duplicate or
          unmatched outputs. Preserve selected rankings for exact native replay.
"""

import csv
import hashlib
import io
import math
import tarfile
from pathlib import PurePosixPath

from common import files

from . import acquisition, patients
from .measurement import ranking
from .models import Resource


def initialize(settings, cohort, engine, study):
    # Phase 1: Acquire the complete checksum-pinned author output archive.
    catalogue = files.read_json(settings.catalogue)
    study.reporter.update("initialization", stage="deposited PhEval rankings")
    path = acquisition.obtain(catalogue["released_results"], settings.directories.system / "downloads/released-results.tar.gz", study.reporter)
    cases = files.read_json(cohort.manifest)["cases"]
    selected = {case["patient_id"] for case in patients.select(cases, settings, catalogue)}
    directory = settings.directories.system / "reference"
    rows = read(path, catalogue["cohort"], cases, selected, directory, study.reporter, inspect=settings.deep_inspection)
    counts = summarize(rows)

    if counts != {key: catalogue["published"][key] for key in ("total", "found", "top_k")}:
        raise ValueError("Recalculated deposited rankings differ from the published counts: " + str(counts))

    # Phase 2: Publish the entire file-level baseline separately from replay selection.
    manifest = directory / "manifest.json"
    document = {"rows": rows, "counts": counts, "published_count_match": True,
                "artifact": catalogue["released_results"], "evaluation": catalogue["evaluation"]}
    files.write_json(manifest, document)
    files.write_json(study.directory / "reference.json", document)

    return Resource(directory, manifest)


def read(path, cohort, cases, selected, directory, reporter, *, inspect=False):
    indexed = {case["patient_id"]: case for case in cases}
    found = set()
    records = []
    marker = ("exomiser-14.0.2-2406", cohort, "pheval_gene_results")

    with tarfile.open(path, "r|gz") as archive:
        for entry in archive:
            parts = PurePosixPath(entry.name).parts

            if not entry.isfile() or len(parts) < 4 or parts[-4:-1] != marker:
                continue

            name = parts[-1]

            if not name.endswith("-pheval_gene_result.tsv"):
                raise ValueError("Unexpected deposited gene-result name")

            identifier = name.removesuffix("-pheval_gene_result.tsv")

            if identifier not in indexed or identifier in found:
                raise ValueError("Duplicate or unmatched deposited output: " + identifier)

            found.add(identifier)
            raw = archive.extractfile(entry).read()
            table = parse(raw, inspect=inspect)
            records.append({"patient_id": identifier, "rank": ranking.truth(indexed[identifier], table),
                            "candidate_count": len(table), "result_sha256": hashlib.sha256(raw).hexdigest()})

            if identifier in selected:
                with files.atomic_file(directory / "rankings" / (identifier + ".tsv")) as temporary:
                    temporary.write_bytes(raw)

            if len(found) % 50 == 0:
                reporter.update("initialization", stage="deposited gene rankings", completed=len(found), total=len(cases))

    if found != indexed.keys():
        raise ValueError("Deposited outputs do not cover the original cohort: " + str(sorted(indexed.keys() - found)))

    return sorted(records, key=lambda row: row["patient_id"])


def parse(raw, *, inspect=False):
    rows = []
    seen = set()

    for row in csv.DictReader(io.StringIO(raw.decode("utf-8")), delimiter="\t"):
        key = (row["gene_identifier"], row["gene_symbol"])
        score, rank = float(row["score"]), float(row["rank"])

        if key in seen or not math.isfinite(score) or not math.isfinite(rank) or rank < 1 or not rank.is_integer():
            raise ValueError("Invalid or duplicate deposited gene result")

        seen.add(key)
        rows.append({"gene_identifier": key[0], "gene_symbol": key[1], "score": score, "rank": int(rank)})

    if not rows or any(row["rank"] > len(rows) for row in rows):
        raise ValueError("Empty rankings or a rank outside the candidate universe")

    if inspect:
        ranks = ranking.tie_ranks(row["score"] for row in rows)

        if any(row["rank"] != ranks[row["score"]] for row in rows):
            raise ValueError("Deposited ranks disagree with pessimistic score ties")

    return rows


def summarize(rows):
    return {"total": len(rows), "found": sum(row["rank"] is not None for row in rows),
            "top_k": {str(k): sum(row["rank"] is not None and row["rank"] <= k for row in rows) for k in (1, 3, 5, 10)}}
