"""Compare each later snapshot with the same patients' publication baselines."""

from collections import defaultdict

from . import metrics


COLUMNS = ("dataset_id", "dataset_date", "novelty_stratum", "tie_policy", "top_k", "paired_cases",
           "later_failed_cases", "baseline_failed_cases", "baseline_missing_cases",
           "baseline_accuracy_percent", "later_accuracy_percent", "inflation_percentage_points")


def summarize(measurements):
    cells, baselines, groups = set(), {}, defaultdict(list)

    for measurement in measurements:
        cell = (measurement.patient_id, measurement.dataset_id)

        if cell in cells:
            raise ValueError("Duplicate patient/snapshot measurement")

        cells.add(cell)

        if measurement.dataset_index == 0:
            if measurement.patient_id in baselines:
                raise ValueError("Multiple baselines for one patient")

            baselines[measurement.patient_id] = measurement
            continue

        for stratum in ("all", measurement.novelty_stratum):
            groups[(measurement.dataset_id, measurement.dataset_date, stratum)].append(measurement)

    rows = []

    for (identifier, date, stratum), later in sorted(groups.items()):
        pairs, excluded = _pair(later, baselines)

        for policy in metrics.POLICIES:
            for k in metrics.THRESHOLDS:
                before = metrics.accuracy([pair[0] for pair in pairs], k, policy=policy)
                after = metrics.accuracy([pair[1] for pair in pairs], k, policy=policy)
                rows.append({"dataset_id": identifier, "dataset_date": date, "novelty_stratum": stratum,
                             "tie_policy": policy, "top_k": k, "paired_cases": len(pairs), **excluded,
                             "baseline_accuracy_percent": before, "later_accuracy_percent": after,
                             "inflation_percentage_points": after - before if pairs else None})

    return rows


def _pair(later, baselines):
    pairs = []
    excluded = {"later_failed_cases": 0, "baseline_failed_cases": 0, "baseline_missing_cases": 0}

    for measurement in later:
        if measurement.outcome == "failed":
            excluded["later_failed_cases"] += 1
            continue

        baseline = baselines.get(measurement.patient_id)

        if baseline is None:
            excluded["baseline_missing_cases"] += 1
            continue

        if baseline.outcome == "failed":
            excluded["baseline_failed_cases"] += 1
            continue

        if baseline.dataset_date >= measurement.dataset_date:
            raise ValueError("A later snapshot must follow the patient's baseline")

        if (baseline.patient_publication_date, baseline.novelty_evidence_id, baseline.novelty_stratum) != (
                measurement.patient_publication_date, measurement.novelty_evidence_id, measurement.novelty_stratum):
            raise ValueError("Paired patient metadata changed")

        pairs.append((baseline, measurement))

    return pairs, excluded
