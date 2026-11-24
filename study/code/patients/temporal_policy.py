"""Apply the finite source-adjudicated date rules before any native scheduling.

The accompanying configuration records authored methods decisions. It contains
no patient observations or scores. Those must come from the pinned upstream
phenopackets. Never infer a date correction from a ranking result.

A date decision changes the publication record only. The discovery assessment
that the catalogue made from the author-reviewed gene audit, the dated curated
assertions and the cohort chronology is kept exactly as it was computed.
"""
import copy
from datetime import date
import json
from pathlib import Path


def apply(rows, decisions=None):
    if decisions is None:
        decisions = json.loads(Path(__file__).with_name("temporal-decisions.json").read_text())["decisions"]
    rules = {r["patient_id"]: r for r in decisions}
    if len(rules) != len(decisions):
        raise ValueError("Duplicate temporal rule")
    seen = set()
    output = []
    for original in rows:
        rule = rules.get(original["patient_id"])
        if rule is None:
            output.append(original)
            continue
        pid = original["patient_id"]
        if pid in seen or original["source_sha256"] != rule["source_sha256"]:
            raise ValueError("Temporal rule patient/source identity changed: " + pid)
        seen.add(pid)
        publication = original.get("publication")
        if not publication or publication["date"] != rule["original_date"]:
            raise ValueError("Fresh publication metadata disagrees with adjudicated source: " + pid)
        row = copy.deepcopy(original)
        record = row["publication"]
        record["original_catalogue_record"] = copy.deepcopy(publication)
        if rule["disposition"] == "correct_known_public_reference_date":
            target = rule["corrected_date"]
            if date.fromisoformat(target).isoformat() != target or target >= publication["date"]:
                raise ValueError("Invalid adjudicated earlier date")
            record.update(date=target, lower=target, upper=target, precision="day", requires_verification=False)
        elif rule["disposition"] == "exclude_temporal_comparison_if_noninvariant":
            lower, upper = rule["lower"], rule["upper"]
            if any(date.fromisoformat(x).isoformat() != x for x in (lower, upper)) or lower > upper:
                raise ValueError("Invalid adjudicated date interval")
            # Scheduling, rather than this shared catalogue, decides invariance
            # for each system. Keep the observed report date within its bounds.
            record.update(lower=lower, upper=upper, requires_verification=False)
        else:
            raise ValueError("Unknown temporal decision")
        record["date_basis"] = "source_adjudication"
        record["date_correction_evidence"] = rule["evidence"]
        record["date_correction_reason"] = rule["reason"]
        if any(row[key] != original[key] for key in original if key != "publication"):
            raise ValueError("Temporal correction changed patient content other than its publication record")
        output.append(row)
    if seen != rules.keys():
        raise ValueError("Adjudicated patients absent from the source catalogue")
    return output
