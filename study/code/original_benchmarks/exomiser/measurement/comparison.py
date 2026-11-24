"""
Unit: original_benchmarks.exomiser.measurement.comparison
Layer: Adapter
Purpose: Preserve exact per-case comparisons and complete discrepancy tables.
Contract: Never relax matching or change original inputs to fit deposited ranks.
"""

import csv
import gzip

from common import files

from .. import reference
from ..engine import projection
from . import ranking


def record(case, published_path, native_path, directory, *, inspect=False):
    published = reference.parse(published_path.read_bytes(), inspect=inspect)
    document = files.read_json(native_path)
    native_digest = projection.native_digest(document)
    observed = ranking.native(document)
    check = ranking.compare(published, observed)

    row = {"patient_id": case["patient_id"], "input_sha256": case["input_sha256"],
           "published_rank": ranking.truth(case, published), "native_rank": ranking.truth(case, observed),
           "native_output_sha256": native_digest, "published_output_sha256": files.digest(published_path), **check}

    if not check["all_gene_scores_and_ranks_match"]:
        path = directory / "native-mismatches" / (case["patient_id"] + ".tsv.gz")
        _differences(path, published, observed)
        row["difference_file"] = path.relative_to(directory).as_posix()
        row["difference_sha256"] = files.digest(path)
        files.write_json(path.parent / (case["patient_id"] + ".json"), row)

    return row


def _differences(path, published, observed):
    with files.atomic_file(path) as temporary:
        with gzip.open(temporary, "wt", encoding="utf-8", newline="") as stream:
            writer = csv.writer(stream, delimiter="\t")
            writer.writerow(["gene_identifier", "gene_symbol", "published_score", "published_rank", "native_score", "native_rank"])

            for difference in ranking.differences(published, observed):
                writer.writerow([difference["gene_identifier"], difference["gene_symbol"],
                                 *(difference["published"] or ("", "")), *(difference["native"] or ("", ""))])
