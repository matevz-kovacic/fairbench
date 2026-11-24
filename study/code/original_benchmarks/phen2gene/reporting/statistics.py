"""
Unit: original_benchmarks.phen2gene.reporting.statistics
Layer: Core
Purpose: Calculate paired endpoints without treating candidate draws as patients.
Contract: Keep patients from one source publication together when resampling.
          Report patient-weighted estimates and explicit uncertainty limitations.
"""

import hashlib

import numpy as np


ARMS = ("released_reference", "rebuilt_reference", "historical")
TOP_K = (1, 3, 10, 50, 100, 250)
STRATA = ("new_disease_gene", "new_association_in_known_gene", "established_association", "unresolved")
BOOTSTRAP_DRAWS = 10000
BOOTSTRAP_SEED = 20261030
COMPARISONS = (("knowledge_timing", "rebuilt_reference", "historical"),
               ("released_vs_historical", "released_reference", "historical"),
               ("reconstruction_control", "released_reference", "rebuilt_reference"))


def compare(records, jobs, *, software_test=False):
    paired = [row for row in records if not row["exclusion"]]
    output = []

    for field, value, selected in _subsets(paired, records):
        points, resampled, cluster_count, status = _estimates(selected, jobs, software_test)

        for name, reference, comparator in COMPARISONS:
            left, right = ARMS.index(reference), ARMS.index(comparator)

            for index, k in enumerate(TOP_K):
                before = [_success(row, comparator, k) for row in selected]
                after = [_success(row, reference, k) for row in selected]
                delta = resampled[:, left, index] - resampled[:, right, index] if resampled is not None else None
                low, high, interval_status = _interval(delta, status)
                output.append({"subset_type": field, "subset": value, "comparison": name,
                               "reference_arm": reference, "comparator_arm": comparator, "top_k": k,
                               "scoring_rule": "author_rounded_median_candidate_background_rank",
                               "same_scoring_rule_in_both_conditions": True,
                               "n": len(selected), "publication_clusters": cluster_count,
                               "reference_successes": sum(after), "comparator_successes": sum(before),
                               "reference_percent": float(points[left, index]) if selected else None,
                               "comparator_percent": float(points[right, index]) if selected else None,
                               "difference_pp": float(points[left, index] - points[right, index]) if selected else None,
                               "difference_ci_low_pp": low, "difference_ci_high_pp": high,
                               "reference_only": sum(b and not a for a, b in zip(before, after)),
                               "comparator_only": sum(a and not b for a, b in zip(before, after)),
                               "both_successful": sum(a and b for a, b in zip(before, after)),
                               "neither_successful": sum(not a and not b for a, b in zip(before, after)),
                               "ci_status": interval_status})

    return output


def _subsets(paired, records):
    yield "overall", "all", paired

    for group in ["AJHG+CSH", *sorted({row["group"] for row in records})]:
        yield "source_group", group, [row for row in paired if row["group"] in group.split("+")]

    for stratum in STRATA:
        yield "stratum", stratum, [row for row in paired if row["stratum"] == stratum]


def _success(row, arm, k):
    return row["arms"][arm]["truth_present"] and row["arms"][arm]["paper_rank"] <= k


def _estimates(rows, jobs, software_test):
    values = np.array([[[_success(row, arm, k) for k in TOP_K] for arm in ARMS] for row in rows], dtype=float)
    clusters = [jobs[row["patient_id"]]["patient"].get("pmid") for row in rows]
    count = len(set(clusters) - {None, ""})
    points = 100 * values.mean(axis=0) if rows else np.zeros((len(ARMS), len(TOP_K)))

    if software_test:
        return points, None, count, "software_validation_only"

    if not rows:
        return points, None, count, "no_pairs"

    if not all(clusters):
        return points, None, count, "missing_publication_cluster"

    if count < 2:
        return points, None, count, "fewer_than_two_publications"

    keys = sorted(set(clusters))
    sizes = np.array([clusters.count(key) for key in keys])
    totals = np.array([values[np.array(clusters) == key].sum(axis=0) for key in keys])
    identities = "\n".join(sorted(row["patient_id"] for row in rows))
    seed = BOOTSTRAP_SEED + int.from_bytes(hashlib.sha256(identities.encode()).digest()[:8], "big")
    random = np.random.Generator(np.random.PCG64(seed))
    weights = random.multinomial(count, np.full(count, 1 / count), size=BOOTSTRAP_DRAWS)
    denominators = weights @ sizes
    samples = 100 * np.tensordot(weights, totals, axes=1) / denominators[:, None, None]

    return points, samples, count, "few_publications" if count < 10 else "ok"


def _interval(samples, status):
    if samples is None:
        return None, None, status

    low, high = np.quantile(samples, [0.025, 0.975], method="linear")

    if np.isclose(low, high):
        return None, None, "degenerate_bootstrap"

    return float(low), float(high), status
