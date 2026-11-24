"""Result tables of a verified Phrank source-removal execution.

Runs in the source-proof image of the temporal run, without network. Its only
input is the output of removal_verify.py (cases.csv with its verification
record); it reads no store and repeats no check. Intervals come from the
temporal analysis's own routine and seed policy (fresh_analysis.interval:
10,000 publication draws, patients resampled with their publication).

Two populations are kept apart, each with its own denominator:
  store_wide       every patient the execution evaluated
  temporal_cohort  the patients with a final-state cell in the temporal run

For the temporal cohort every patient keeps three credits: final and untreated
(c_F, the same cell by verification), historical (c_H, the temporal baseline)
and removal (c_R). The directions of d_H = c_F - c_H and d_R = c_F - c_R are
cross-tabulated from exact fractions, so "unchanged" means equal, not close.
Agreement between the two contrasts is agreement only; the removal effect is
never divided by the temporal increase.

A table made from a rehearsal carries the rehearsal's mark and is not a result.
"""
import argparse
import csv
import hashlib
import json
import sys
from collections import Counter
from fractions import Fraction
from pathlib import Path

import numpy as np

sys.path.insert(0, "/opt/analysis")
import fresh_analysis  # noqa: E402  (the temporal analysis module, inside the image)

THRESHOLDS = (1, 3, 10)
DIRECTIONS = ("less", "same", "more")


def require(condition, message):
    if not condition:
        raise ValueError(message)


def sha(path):
    with Path(path).open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def fraction(text):
    numerator, denominator = text.split("/")
    return Fraction(int(numerator), int(denominator))


def direction(alternative, final):
    """How the credit under an alternative condition compares with the untreated final credit."""
    return "less" if alternative < final else "more" if alternative > final else "same"


def summary(rows, scope, alternative, label, draws):
    """Paired contrast final minus alternative, in percentage points, for each threshold."""
    clusters = [row["publication"] for row in rows]
    identity = "phrank source removal\n" + label + "\n" + "\n".join(sorted(row["patient_id"] for row in rows))
    final = {k: [fraction(row["untreated_top%d" % k]) for row in rows] for k in THRESHOLDS}
    other = {k: [fraction(row["%s_top%d" % (alternative, k)]) for row in rows] for k in THRESHOLDS}
    changes = np.column_stack([[float(a - b) for a, b in zip(final[k], other[k])] for k in THRESHOLDS])
    low, high, publications = fresh_analysis.interval(changes, clusters, identity, draws=draws)
    result = []
    for index, k in enumerate(THRESHOLDS):
        moved = Counter(direction(b, a) for a, b in zip(final[k], other[k]))
        result.append({"scope": scope, "contrast": "untreated_final_minus_" + alternative, "top_k": k, "patients": len(rows),
                       "publications": publications,
                       "untreated_final_percent": float(100 * sum(final[k]) / len(rows)),
                       alternative + "_percent": float(100 * sum(other[k]) / len(rows)),
                       "difference_pp": float(100 * (sum(final[k]) - sum(other[k])) / len(rows)),
                       "ci_low_pp": float(low[index]), "ci_high_pp": float(high[index]),
                       "less_credit_under_alternative": moved["less"], "same_credit": moved["same"],
                       "more_credit_under_alternative": moved["more"]})
    return result


def tables(arguments):
    source = Path(arguments.verification)
    verification = json.loads((source / "removal-verification.json").read_text(encoding="utf-8"))
    require(verification["status"] == "verified" and sha(source / "cases.csv") == verification["cases"]["sha256"],
            "cases.csv is not the verified table")
    with (source / "cases.csv").open(encoding="utf-8", newline="") as stream:
        rows = list(csv.DictReader(stream))
    require(len(rows) == verification["cases"]["rows"] and len({row["patient_id"] for row in rows}) == len(rows), "Unexpected case table")
    cohort = [row for row in rows if row["in_temporal_cohort"] == "True"]
    summaries = summary(rows, "store_wide", "removed", "store_wide", arguments.draws)
    paired = {}
    if len({row["publication"] for row in cohort}) > 1:
        summaries += summary(cohort, "temporal_cohort", "removed", "temporal_cohort removed", arguments.draws)
        summaries += summary(cohort, "temporal_cohort", "historical", "temporal_cohort historical", arguments.draws)
        for k in THRESHOLDS:
            counts = Counter((direction(fraction(row["historical_top%d" % k]), fraction(row["untreated_top%d" % k])),
                              direction(fraction(row["removed_top%d" % k]), fraction(row["untreated_top%d" % k]))) for row in cohort)
            paired[k] = [{"historical_credit": historical, **{"removal_" + removal: counts[(historical, removal)] for removal in DIRECTIONS},
                          "total": sum(counts[(historical, removal)] for removal in DIRECTIONS)} for historical in DIRECTIONS]
            require(sum(row["total"] for row in paired[k]) == len(cohort), "Paired table does not recombine")
    output = Path(arguments.output)
    output.mkdir(parents=True, exist_ok=True)
    fields = sorted({name for row in summaries for name in row}, key=lambda name: (name not in ("scope", "contrast", "top_k"), name))
    with (output / "removal-summary.csv").open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=fields, lineterminator="\n", restval="")
        writer.writeheader()
        writer.writerows(summaries)
    for k, table in paired.items():
        with (output / ("paired-directions-top%d.csv" % k)).open("w", encoding="utf-8", newline="") as stream:
            writer = csv.DictWriter(stream, fieldnames=list(table[0]), lineterminator="\n")
            writer.writeheader()
            writer.writerows(table)
    fractional = sum(fraction(row["untreated_top1"]).denominator != 1 for row in cohort)
    report = {"status": "tables_written", "mode": verification["mode"], "sealed": verification["sealed"],
              "verification_sha256": sha(source / "removal-verification.json"), "cases_sha256": verification["cases"]["sha256"],
              "tables_program_sha256": sha(Path(__file__)), "interval_routine_sha256": sha(Path(fresh_analysis.__file__)),
              "patients": {"store_wide": len(rows), "temporal_cohort": len(cohort)},
              "causal_gene_no_longer_a_candidate_after_removal": {
                  "store_wide": sum(row["removed_outcome"] == "not_ranked" and row["untreated_outcome"] == "ranked" for row in rows),
                  "temporal_cohort": sum(row["removed_outcome"] == "not_ranked" and row["untreated_outcome"] == "ranked" for row in cohort)},
              "audit_classes": verification["checks"]["classes"], "models": verification["checks"]["models"],
              "temporal_cohort_patients_with_fractional_final_top1_credit": fractional,
              "bootstrap": {"routine": "fresh_analysis.interval", "draws": arguments.draws, "base_seed": fresh_analysis.SEED,
                            "unit": "publication"},
              "files": {path.name: sha(path) for path in sorted(output.glob("*.csv"))},
              "reading": ("difference_pp is untreated final credit minus the credit under the alternative condition, in percentage points. "
                          "Rows of a paired table: credit at the historical baseline relative to the untreated final credit; columns: "
                          "credit after removal relative to the untreated final credit.")}
    (output / "removal-tables.json").write_text(json.dumps(report, indent=2, allow_nan=False) + "\n", encoding="utf-8", newline="\n")
    print(json.dumps(report, indent=2))
    for row in summaries:
        print("%-16s %-34s top%-2d n=%d  %.2f -> %.2f  difference %.2f pp [%.2f, %.2f]" % (
            row["scope"], row["contrast"], row["top_k"], row["patients"], row["untreated_final_percent"],
            row.get("removed_percent", row.get("historical_percent")), row["difference_pp"], row["ci_low_pp"], row["ci_high_pp"]))
    for k, table in paired.items():
        print("paired directions, top-%d (rows: historical; columns: after removal less / same / more)" % k)
        for row in table:
            print("   %-5s %6d %6d %6d %7d" % (row["historical_credit"], row["removal_less"], row["removal_same"], row["removal_more"], row["total"]))
    return 0


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--verification", type=Path, default=Path("/verification"), help="Output directory of removal_verify.py, read-only.")
    parser.add_argument("--output", type=Path, default=Path("/output"))
    parser.add_argument("--draws", type=int, default=fresh_analysis.DRAWS)
    return tables(parser.parse_args(argv))


if __name__ == "__main__":
    sys.exit(main())
