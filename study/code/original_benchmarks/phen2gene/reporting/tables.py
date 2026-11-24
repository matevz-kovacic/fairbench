"""
Unit: original_benchmarks.phen2gene.reporting.tables
Layer: Core
Purpose: Produce cohort, paired, replay and patient-level publication tables.
Contract: Exclusions precede outcomes; every planned patient has one result.
          An unresolved discovery stratum is never labelled established disease.
"""

from collections import Counter
from ..measurement.scoring import replay_exclusion, replay_matches

from . import statistics


def create(records, plan):
    jobs = {job["patient"]["patient_id"]: job for job in plan["jobs"]}
    comparisons = statistics.compare(records, jobs, software_test=plan["dry_run"])
    patients = [_patient(row, jobs[row["patient_id"]]) for row in records]
    primary = [row for row in comparisons if row["subset_type"] == "overall" and row["top_k"] in (1, 3, 10)]
    missing = sum(row["stratum"] == "unresolved" and not row["exclusion"] for row in records)

    return {"primary": primary, "comparisons": comparisons, "patients": patients,
            "cohort_flow": _flow(records, plan), "replay": _replay(records),
            "snapshots": _snapshots(plan, records), "unresolved_strata": missing}


def validate(records, plan):
    ids = [row["patient_id"] for row in records]
    jobs = {job["patient"]["patient_id"]: job for job in plan["jobs"]}

    if len(ids) != len(set(ids)) or len(jobs) != len(plan["jobs"]) or set(ids) != set(jobs):
        raise ValueError("Report requires exactly one result for every planned patient")

    for row in records:
        job = jobs[row["patient_id"]]
        exclusion = replay_exclusion(job["exclusion"], row["reference_check"])
        expected = {"released_reference"} if exclusion else set(statistics.ARMS)

        if row["exclusion"] != exclusion or set(row["arms"]) != expected:
            raise ValueError("Incomplete or inconsistent paired measurement: " + row["patient_id"])

        if row["software_test_only"] != plan["dry_run"]:
            raise ValueError("Invalid run type: " + row["patient_id"])

        if row["stratum"] not in statistics.STRATA:
            raise ValueError("Unknown discovery stratum: " + row["stratum"])

        for arm in row["arms"].values():
            if type(arm["paper_rank"]) is not int or arm["paper_rank"] < 1:
                raise ValueError("Invalid paper endpoint rank: " + row["patient_id"])

            if not arm["truth_present"] and arm["paper_rank"] != 1000:
                raise ValueError("Absent causal gene must remain an unsuccessful retrieval")


def _patient(row, job):
    case = job["patient"]
    published = job.get("publication") or {}
    state = job.get("state") or {}
    output = {"patient_id": row["patient_id"], "group": row["group"], "gene_symbol": row["gene_symbol"],
              "pmid": case.get("pmid"), "input_sha256": case["input_sha256"],
              "date_basis": job.get("date_basis", "not_recorded_in_saved_run"),
              "publication_lower": published.get("lower"), "publication_upper": published.get("upper"),
              "cutoff": job["cutoff"], "historical_state": state.get("id"),
              "state_available_before": state.get("available_before"), "stratum": row["stratum"],
              "exclusion": row["exclusion"], "planned_exclusion": job["exclusion"],
              "replay_matches": replay_matches(row["reference_check"]),
              "replay_maximum_score_difference": row["reference_check"]["maximum_normalized_score_difference"],
              "software_test_only": row["software_test_only"]}

    for arm in statistics.ARMS:
        values = row["arms"].get(arm, {})

        for key in ("paper_rank", "paper_tie_best", "paper_tie_worst", "full_rank", "candidate_count", "truth_present"):
            output[arm + "_" + key] = values.get(key)

    return output


def _flow(records, plan):
    selected = len(records)
    excluded = Counter(row["exclusion"] for row in records if row["exclusion"])
    counts = [("original_input_files", plan["original_input_count"]),
              ("not_selected_for_this_run", plan["original_input_count"] - selected),
              ("selected_for_replay", selected), ("excluded_from_temporal_comparison", sum(excluded.values())),
              ("paired_temporal_comparison", selected - sum(excluded.values()))]
    counts.extend(("exclusion:" + key, value) for key, value in sorted(excluded.items()))

    return [{"stage": key, "n": count} for key, count in counts]


def _replay(records):
    output = []

    for group in ["all", "AJHG+CSH", *sorted({row["group"] for row in records})]:
        rows = [row for row in records if group == "all" or row["group"] in group.split("+")]
        mismatches = sum(not replay_matches(row["reference_check"]) for row in rows)
        rows = [row for row in rows if replay_matches(row["reference_check"])]

        for k in statistics.TOP_K:
            successes = sum(row["arms"]["released_reference"]["truth_present"]
                            and row["arms"]["released_reference"]["paper_rank"] <= k for row in rows)
            output.append({"group": group, "top_k": k, "n": len(rows), "successes": successes,
                           "replay_mismatches_excluded": mismatches,
                           "accuracy_percent": 100 * successes / len(rows) if rows else None})

    return output


def _snapshots(plan, records):
    states, counts = {}, Counter()
    included = {row["patient_id"] for row in records if not row["exclusion"]}

    for job in plan["jobs"]:
        if job["patient"]["patient_id"] not in included:
            continue

        state = job["state"]
        states[state["id"]] = state
        counts[state["id"]] += 1

    return [{"state_id": key, "patients": counts[key], "available_before": state["available_before"],
             "bundle_date": state["bundle"]["commit_date"], "profile_date": state["profiles"]["date"],
             "bundle_sha256": state["bundle"]["sha256"], "profile_sha256": state["profiles"]["sha256"]}
            for key, state in sorted(states.items())]
