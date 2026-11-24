"""
Unit: original_benchmarks.phen2gene.measurement.summary
Layer: Core
Purpose: Summarize paired performance for the measurement result manifest.
Contract: Same denominator in paired arms; smoke tests are not research estimates.
          Author reference and regenerated reference differences stay explicit.
"""

from collections import Counter
from .scoring import replay_matches


def create(records, inputs, plan):
    paired = [row for row in records if "historical" in row["arms"] and "rebuilt_reference" in row["arms"]]
    comparisons = []

    for group in ["all", *sorted({row["group"] for row in records})]:
        selected = [row for row in paired if group == "all" or row["group"] == group]
        comparisons.extend(_comparisons(selected, "group", group))

    for stratum in sorted({row["stratum"] for row in paired}):
        comparisons.extend(_comparisons([row for row in paired if row["stratum"] == stratum], "stratum", stratum))

    baseline = []

    for group in ["all", "AJHG+CSH", *sorted({row["group"] for row in records})]:
        selected = [row for row in records if replay_matches(row["reference_check"])
                    and (group == "all" or row["group"] in group.split("+"))]

        for k in (1, 3, 10, 50, 100, 250):
            success = sum(row["arms"]["released_reference"]["truth_present"] and row["arms"]["released_reference"]["paper_rank"] <= k for row in selected)
            baseline.append({"group": group, "top_k": k, "n": len(selected), "successes": success,
                             "accuracy_percent": 100 * success / len(selected) if selected else None})

    return {"status": "software_validation" if plan["dry_run"] else "complete",
            "selected_cases": len(records), "paired_cases": len(paired), "source_cohort_cases": inputs["archive"]["expected_input_files"],
            "research_pairs": 0 if plan["dry_run"] else len(paired),
            "exclusions": dict(Counter(row["exclusion"] for row in records if row["exclusion"])),
            "replay_checks_passed": sum(replay_matches(row["reference_check"]) for row in records),
            "replay_checks_failed": sum(not replay_matches(row["reference_check"]) for row in records),
            "reference_performance": baseline, "paired_comparisons": comparisons,
            "truth_without_input": inputs["truth_without_input"],
            "limitations": [
                "Dates use the main study's earliest print/electronic source-paper rule, with documented earlier-case corrections. This is not an exhaustive search of every patient's prior appearances.",
                "Missing dates, unresolved metadata and known prior-case identity ambiguities are excluded. Date ranges must select the same snapshot throughout their bounds.",
                "Smoke tests remain software validation, even when their date metadata passes the study's eligibility rules.",
                "Historical states are the latest recovered inputs, not a guarantee of all knowledge available then.",
                "Fixed generator coefficients may themselves have been learned using later data; the experiment changes knowledge inputs only.",
                "Released weights cannot yet be regenerated exactly. Rebuilt reference isolates this discrepancy from the historical comparison.",
                "The released AJHG+CSH files contain 155 inputs, whereas the paper aggregation used a denominator of 156; missing files are not invented.",
                "Rank differences are not a proven lower bound on the total contamination effect or a correction of the whole paper.",
            ]}


def _comparisons(rows, field, value):
    output = []

    for reference in ("released_reference", "rebuilt_reference"):
        for k in (1, 3, 10, 50, 100, 250):
            before = [row["arms"]["historical"]["truth_present"] and row["arms"]["historical"]["paper_rank"] <= k for row in rows]
            after = [row["arms"][reference]["truth_present"] and row["arms"][reference]["paper_rank"] <= k for row in rows]
            output.append({field: value, "reference_arm": reference, "top_k": k, "n": len(rows),
                           "historical_successes": sum(before), "reference_successes": sum(after),
                           "gained": sum(b and not a for a, b in zip(before, after)),
                           "lost": sum(a and not b for a, b in zip(before, after)),
                           "difference_pp": 100 * (sum(after) - sum(before)) / len(rows) if rows else None})

    return output


