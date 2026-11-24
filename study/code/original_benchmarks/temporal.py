"""
Unit: original_benchmarks.temporal
Layer: Core
Purpose: Enforce publication intervals and whole-state temporal eligibility.
Contract: Every selected component must precede the earliest possible case date.
          Malformed or missing dates are exclusions, never silently ordered text.
"""

from datetime import date


def publication_issue(value):
    if not value or not value.get("lower") or not value.get("upper"):
        return "publication_date_missing"

    try:
        bounds = [date.fromisoformat(value[key]) for key in ("lower", "upper")]

    except (ValueError, TypeError):
        return "publication_date_invalid"

    if any(bound.isoformat() != value[key] for key, bound in zip(("lower", "upper"), bounds)):
        return "publication_date_invalid"

    if bounds[0] > bounds[1]:
        return "publication_interval_inverted"

    return None


def require_prepublication(state, jobs):
    components = state.get("components") or {key: state[key] for key in ("bundle", "profiles")}
    dates = [item.get("date") or item.get("commit_date") for item in components.values()]

    for value in dates:
        if publication_issue({"lower": value, "upper": value}):
            raise ValueError("Historical component has an invalid date")

    for job in jobs:
        publication = job.get("publication") or job["patient"].get("publication")

        if publication_issue(publication) or job["exclusion"] or job["state"] != state:
            raise ValueError("Historical execution differs from the eligible frozen plan")

        if max(dates) >= publication["lower"]:
            raise ValueError("Historical state contains information at or after the case cutoff")
