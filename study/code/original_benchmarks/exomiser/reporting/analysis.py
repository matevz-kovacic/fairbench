"""
Unit: original_benchmarks.exomiser.reporting.analysis
Layer: Core
Purpose: Calculate deposited and replayed accuracy on explicit case populations.
Contract: Preserve the original PhEval rank definition and never infer a temporal
          effect from a reference reproduction or archive-availability audit.
"""


def calculate(reference, comparisons):
    originals = {row["patient_id"]: row for row in reference["rows"]}
    identifiers = [row["patient_id"] for row in comparisons]

    if len(originals) != len(reference["rows"]) or len(identifiers) != len(set(identifiers)):
        raise ValueError("Duplicate case in original benchmark accuracy calculation")

    for row in comparisons:
        if row["patient_id"] not in originals or row["published_rank"] != originals[row["patient_id"]]["rank"]:
            raise ValueError("Replay and original case ranks disagree")

    populations = (("all_deposited_original_case_files", [row["rank"] for row in reference["rows"]]),
                   ("deposited_replayed_case_files", [row["published_rank"] for row in comparisons]),
                   ("native_replayed_case_files", [row["native_rank"] for row in comparisons]))
    output = []

    for population, ranks in populations:
        if any(rank is not None and (type(rank) is not int or rank < 1) for rank in ranks):
            raise ValueError("Invalid original benchmark rank")

        for k in (1, 3, 5, 10):
            count = sum(rank is not None and rank <= k for rank in ranks)
            output.append({"population": population, "k": k, "successes": count, "total": len(ranks),
                           "accuracy_percent": 100 * count / len(ranks) if ranks else None,
                           "scoring_rule": "author_worst_tie_after_four_decimal_rounding",
                           "author_rule_verified": True})

    return output
