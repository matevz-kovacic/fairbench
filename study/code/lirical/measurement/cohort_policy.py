"""Apply the documented signed-input exclusion before the definitive run.

This is a source-adjudicated input conflict, not an exclusion based on accuracy.
Keep the source patient unchanged for the other systems, and do not remove one
of the conflicting findings to obtain an apparently successful LIRICAL result.
"""
from copy import deepcopy

PATIENT = "PMID_40081376_Individual_25"
SOURCE_SHA256 = "d058f7637f65d48a70c41c224961b5a1fb9349668c3438e4c100e034220edf3c"


def apply(cases):
    rows, seen = [], 0
    for case in cases:
        if case["patient_id"] != PATIENT:
            rows.append(case)
            continue
        seen += 1
        if (case["source_sha256"] != SOURCE_SHA256 or "HP:0001655" not in case["hpo_ids"]
                or "HP:0001631" not in case["excluded_hpo_ids"]):
            raise ValueError("Known LIRICAL sign-conflict adjudication no longer matches its source")
        if case.get("exclusion"):
            raise ValueError("LIRICAL conflict patient already has a different exclusion")
        row = deepcopy(case)
        row["exclusion"] = "exclude_signed_input_conflict_at_baseline"
        rows.append(row)
    if seen != 1:
        raise ValueError("Known signed-input conflict missing or duplicated in source catalogue")
    return rows
