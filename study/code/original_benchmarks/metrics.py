"""
Unit: original_benchmarks.metrics
Layer: Core
Purpose: Validate saved rank evidence and evaluate explicit Top-k tie policies.
Contract: Use the same selected rule in both conditions. A sensitivity rule is
          never silently substituted for the original authors' reported endpoint.
"""

import math


def validate_rank(result):
    if type(result.get("present")) is not bool:
        raise ValueError("Rank evidence must state whether the target is present")

    count = result.get("candidate_count")

    if type(count) is not int or count < 0:
        raise ValueError("Invalid candidate count")

    if not result["present"]:
        if result.get("tie_count") != 0 or any(result.get(key) is not None for key in ("rank", "best", "worst")):
            raise ValueError("An absent target cannot have rank or tie evidence")

        return

    best, worst, position, ties = (result.get(key) for key in ("best", "worst", "rank", "tie_count"))

    if any(type(value) is not int for value in (best, worst, position, ties)):
        raise ValueError("Rank bounds and tie counts must be integers")

    if not 1 <= best <= position <= worst <= count or ties != worst - best + 1:
        raise ValueError("Inconsistent rank bounds or tie count")

    if "score" in result and (type(result["score"]) not in (int, float) or not math.isfinite(result["score"])):
        raise ValueError("Invalid saved target score")


def success(result, k, policy="tie_average"):
    if type(k) is not int or k < 1:
        raise ValueError("Top-k threshold must be a positive integer")

    if policy not in ("tie_average", "best", "worst", "rank", "native_rank"):
        raise ValueError("Unknown tie policy")

    if not result["present"]:
        return 0.0

    match policy:
        case "tie_average":
            return min(1.0, max(0.0, (k - result["best"] + 1) / result["tie_count"]))

        case _:
            return float(result[policy] <= k)


def policy(system):
    match system:
        case "exomiser":
            return {"target": "gene", "author_rule_verified": True,
                    "rule": "Round combined scores to four decimals, then descending worst-tie rank (PhEval).",
                    "precision": "four decimal places before ranking", "same_rule_in_both_conditions": True}

        case "phen2gene":
            return {"target": "gene", "author_rule_verified": True,
                    "rule": "Authors' rounded median rank over ten released candidate backgrounds; retain scorer tie order.",
                    "precision": "full scorer precision for ordering", "same_rule_in_both_conditions": True}

        case "lirical":
            return {"target": "disease", "author_rule_verified": True,
                    "rule": "Use the consecutive disease rank assigned by the original LIRICAL 1.0.0 evaluator, including its native tie order.",
                    "precision": "native posterior scores without additional rounding", "same_rule_in_both_conditions": True,
                    "source_commit": "5d11e750e9faf403e0aeb027ae14cfef8511189f",
                    "source_methods": ["CaseEvaluator.evaluateRanks", "PhenoOnlyCaseSimulator.run"],
                    "limitation": "The scoring rule is verified; the original 2019 knowledge reference has not been recovered."}

        case "phen2disease":
            return {"target": "gene (primary); disease (secondary)",
                    "author_rule_verified": False, "same_rule_in_both_conditions": True,
                    "rule": "Uniform expected Top-k credit over tied positions; best/worst and ordered-rank sensitivities.",
                    "precision": "absolute tie tolerance 1e-12",
                    "limitation": "The author exporter sorts scores with pandas.sort_values without an explicit tie rule. The original evaluation tie convention and tied candidate order have not been verified; fractional credit is a sensitivity convention, not a reproduced author endpoint."}

        case _:
            raise ValueError("Unknown original-benchmark system")
