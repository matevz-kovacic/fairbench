"""
Unit: exomiser.dataset_intervals.dating
Layer: Core
Purpose: Assign a reproducible publication date or estimate to every component release.
Contract: Pure functions over validated catalogue rows. Prefer announcement dates,
          then dated software/maintainer availability evidence. Estimate remaining
          dates from YYMM plus the median lag of up to four nearest dated releases
          of the same component. With no anchors, use the nominal month's last day.
          Constrain estimates by known availability, the study horizon and version
          order. Dates may be equal but cannot decrease as versions increase.
          Preserve raw estimates, calibration records and adjustments. Never use
          server Last-Modified, ZIP timestamps or filesystem dates. Estimates are
          working study boundaries, not demonstrated first-publication dates.
"""

from calendar import monthrange
from datetime import date, timedelta
from math import floor
from statistics import median


def assign_dates(rows, study_date):
    # Phase 1: Keep independent component histories in numeric release order.
    histories = _component_histories(rows, study_date)

    # Phase 2: Estimate missing dates and enforce each history's constraints.
    dated = []

    for history in histories:
        dated.extend(_date_history(history, study_date))

    return sorted(dated, key=lambda row: (row["release"], row["component"]))


def _component_histories(rows, study_date):
    rows = [row for row in rows if _nominal_date(row["release"]) <= study_date]
    components = sorted({row["component"] for row in rows})
    histories = []

    for component in components:
        history = [row for row in rows if row["component"] == component]
        histories.append(sorted(history, key=lambda row: row["release"]))

    return histories


def _date_history(history, study_date):
    anchors = _anchors(history)
    upper_bounds = _upper_bounds(history, anchors, study_date)
    dated = []
    previous_date = None

    for row, upper_bound in zip(history, upper_bounds):
        anchor = anchors.get(row["release"])
        decision = anchor

        if anchor is None:
            decision = _estimate(row, anchors)

        dated_row = _constrain(row, decision, anchor is not None, previous_date, upper_bound)
        dated.append(dated_row)
        previous_date = date.fromisoformat(dated_row["publication_date"])

    return dated


def _anchors(history):
    anchors = {}

    for row in history:
        selected_date = row["announcement_date"]
        method = "data_announcement"
        confidence = "documented"
        is_estimate = False

        if selected_date and row["date_basis"] == "release_announcement_assumed":
            method = "release_announcement_assumed"
            confidence = "moderate"
            is_estimate = True

        if not selected_date:
            if row["date_basis"] not in ("software_release", "maintainer_comment"):
                continue

            selected_date = row["available_by"]
            method = "documented_availability_estimate"
            confidence = "moderate"
            is_estimate = True

        anchors[row["release"]] = {
            "release": row["release"],
            "component": row["component"],
            "date": selected_date,
            "method": method,
            "confidence": confidence,
            "is_estimate": is_estimate,
            "evidence_urls": row["evidence_urls"],
        }

    return anchors


def _upper_bounds(history, anchors, study_date):
    upper_bounds = []
    latest = study_date

    for row in reversed(history):
        if row["available_by"]:
            latest = min(latest, date.fromisoformat(row["available_by"]))

        anchor = anchors.get(row["release"])

        if anchor is not None:
            latest = min(latest, date.fromisoformat(anchor["date"]))

        upper_bounds.append(latest)

    return list(reversed(upper_bounds))


def _estimate(row, anchors):
    nominal = _nominal_date(row["release"])
    neighbours = sorted(
        anchors.values(),
        key=lambda anchor: (abs(_month_index(anchor["release"]) - _month_index(row["release"])), anchor["release"]),
    )[:4]

    if not neighbours:
        lag = monthrange(nominal.year, nominal.month)[1] - 1
        method = "release_month_end_estimate"

    else:
        lags = []

        for anchor in neighbours:
            anchor_date = date.fromisoformat(anchor["date"])
            lags.append((anchor_date - _nominal_date(anchor["release"])).days)

        lag = floor(median(lags) + 0.5)
        method = "calibrated_release_month_estimate"

    estimate = nominal + timedelta(days=lag)

    return {
        "date": estimate.isoformat(),
        "method": method,
        "confidence": "low",
        "is_estimate": True,
        "lag_days": lag,
        "calibration": neighbours,
    }


def _constrain(row, decision, anchored, previous_date, upper_bound):
    candidate = date.fromisoformat(decision["date"])
    lower_bound = previous_date or date.min

    if lower_bound > upper_bound:
        raise _date_error(row, "Known availability and version ordering are inconsistent.")

    if anchored and not lower_bound <= candidate <= upper_bound:
        raise _date_error(row, "Dated evidence contradicts version ordering or known availability.")

    assigned = max(lower_bound, min(candidate, upper_bound))
    details = dict(decision)
    details["raw_date"] = decision["date"]
    details["previous_version_date"] = previous_date.isoformat() if previous_date else None
    details["latest_allowed_date"] = upper_bound.isoformat()
    details["adjusted_for_constraints"] = assigned != candidate

    return row | {
        "publication_date": assigned.isoformat(),
        "publication_method": decision["method"],
        "publication_confidence": decision["confidence"],
        "publication_is_estimate": decision["is_estimate"],
        "publication_details": details,
    }


def _nominal_date(tag):
    return date(2000 + int(tag[:2]), int(tag[2:]), 1)


def _month_index(tag):
    return int(tag[:2]) * 12 + int(tag[2:])


def _date_error(row, message):
    return ValueError({
        "code": "publication_date_conflict",
        "message": message,
        "context": {"release": row["release"], "component": row["component"]},
    })
