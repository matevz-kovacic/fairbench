"""
Unit: original_benchmarks.lirical.reporting.analysis
Layer: Core
Purpose: Calculate per-cohort paired accuracy, tie and snapshot-age sensitivities.
Contract: Never pool overlapping source cohorts as independent patients. Confidence
          intervals resample whole source publications and preserve patient pairs.
"""

import hashlib
from collections import Counter

import numpy as np

from original_benchmarks.metrics import success, validate_rank


TOP_K = (1, 3, 5, 10, 20, 50, 100)
POLICIES = ("native_rank", "tie_average", "worst", "best", "rank")
STRATA = ("new_disease_gene", "new_association_in_known_gene", "established_association", "unresolved")
DRAWS = 10000
SEED = 20261030


def validate(records, plan):
    jobs = {job["patient"]["patient_id"]: job for job in plan["jobs"]}
    identifiers = [row["patient_id"] for row in records]

    if len(identifiers) != len(set(identifiers)) or len(jobs) != len(plan["jobs"]) or set(identifiers) != set(jobs):
        raise ValueError("Report requires exactly one result for every selected entry")

    for row in records:
        expected = {"rebuilt_reference"} if row["exclusion"] else {"rebuilt_reference", "historical"}

        if set(row["arms"]) != expected or row["exclusion"] != jobs[row["patient_id"]]["exclusion"] or row["software_test_only"] != plan["dry_run"]:
            raise ValueError("Incomplete or inconsistent paired result: " + row["patient_id"])

        for arm in row["arms"].values():
            for target in ("disease",):
                validate_rank(arm[target])
                result = arm[target]
                native = result.get("native_rank")

                if result["present"]:
                    if type(native) is not int or not result["best"] <= native <= result["worst"]:
                        raise ValueError("Missing or invalid original LIRICAL rank: " + row["patient_id"])

                elif native is not None:
                    raise ValueError("An absent target cannot have a native LIRICAL rank")


def calculate(records, plan):
    paired, replay, flow = [], [], []

    for cohort in sorted({row["cohort"] for row in records}):
        selected = [row for row in records if row["cohort"] == cohort]
        eligible = [row for row in selected if not row["exclusion"]]
        exclusions = Counter(row["exclusion"] for row in selected if row["exclusion"])
        flow.extend([{"cohort": cohort, "stage": "selected_original_entries", "n": len(selected)},
                     {"cohort": cohort, "stage": "eligible_pairs", "n": len(eligible)}])
        flow.extend({"cohort": cohort, "stage": "exclusion:" + key, "n": value} for key, value in sorted(exclusions.items()))

        for target in ("disease",):
            baseline = [row for row in selected if row["disease_id"]]

            for k in TOP_K:
                successes = sum(success(row["arms"]["rebuilt_reference"][target], k, "native_rank") for row in baseline)
                replay.append({"cohort": cohort, "target": target, "top_k": k, "n": len(baseline),
                               "expected_successes": successes, "accuracy_percent": 100 * successes / len(baseline) if baseline else None,
                               "tie_policy": "native_rank", "author_tie_rule_verified": True, "exact_paper_replay": False})

            candidates = [row for row in eligible if row["disease_id"]]

            for name, subset in _subsets(candidates):
                paired.extend(_compare(subset, cohort, target, name, plan["dry_run"]))

    return {"comparisons": paired, "reference": replay, "flow": flow,
            "primary": [row for row in paired if row["subset"] == "all_eligible" and row["target"] == "disease"
                        and row["tie_policy"] == "native_rank" and row["top_k"] in (1, 3, 10)]}


def _subsets(rows):
    yield "all_eligible", rows

    for label in STRATA:
        yield "stratum:" + label, [row for row in rows if row["stratum"] == label]

    for days in (90, 180, 365):
        yield "oldest_component_at_most_" + str(days) + "_days", [row for row in rows if max(row["component_age_days"].values()) <= days]


def _compare(rows, cohort, target, subset, dry_run):
    endpoints = [(policy, k) for policy in POLICIES for k in TOP_K]
    values = np.array([[[success(row["arms"][arm][target], k, policy) for policy, k in endpoints]
                        for arm in ("rebuilt_reference", "historical")] for row in rows])
    intervals, count, status = _bootstrap(rows, values, dry_run)
    output = []

    for index, (policy, k) in enumerate(endpoints):
        left = values[:, 0, index] if rows else np.array([])
        right = values[:, 1, index] if rows else np.array([])
        low, high, ci_status = _interval(intervals[:, index] if intervals is not None else None, status)
        output.append({"cohort": cohort, "target": target, "subset": subset, "tie_policy": policy, "top_k": k,
                       "n": len(rows), "publication_clusters": count,
                       "reference_arm": "rebuilt_reference", "comparator_arm": "historical",
                       "same_scoring_rule_in_both_conditions": True, "author_tie_rule_verified": policy == "native_rank",
                       "reference_expected_successes": float(left.sum()), "historical_expected_successes": float(right.sum()),
                       "reference_percent": float(100 * left.mean()) if rows else None,
                       "historical_percent": float(100 * right.mean()) if rows else None,
                       "difference_pp": float(100 * (left - right).mean()) if rows else None,
                       "difference_ci_low_pp": low, "difference_ci_high_pp": high, "ci_status": ci_status,
                       "higher_reference_success_probability": int((left > right).sum()),
                       "higher_historical_success_probability": int((right > left).sum())})

    return output


def _bootstrap(rows, values, dry_run):
    clusters = ["PMID:" + row["pmid"] if row["pmid"] else "DOI:" + row["doi"] if row["doi"] else None for row in rows]
    count = len(set(clusters) - {None})

    if dry_run:
        return None, count, "software_validation_only"

    if not rows:
        return None, count, "no_pairs"

    if None in clusters or count < 2:
        return None, count, "insufficient_publication_clusters"

    keys = sorted(set(clusters))
    sizes = np.array([clusters.count(key) for key in keys])
    changes = values[:, 0, :] - values[:, 1, :]
    totals = np.array([changes[np.array(clusters) == key].sum(axis=0) for key in keys])
    checksum = hashlib.sha256("\n".join(sorted(row["patient_id"] for row in rows)).encode()).digest()
    random = np.random.Generator(np.random.PCG64(SEED + int.from_bytes(checksum[:8], "big")))
    weights = random.multinomial(count, np.full(count, 1 / count), size=DRAWS)

    return 100 * (weights @ totals) / (weights @ sizes)[:, None], count, "few_publications" if count < 10 else "ok"


def _interval(samples, status):
    if samples is None:
        return None, None, status

    lower, upper = np.quantile(samples, [0.025, 0.975], method="linear")

    if np.isclose(lower, upper):
        return None, None, "degenerate_bootstrap"

    return float(lower), float(upper), status
