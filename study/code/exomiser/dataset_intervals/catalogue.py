"""
Unit: exomiser.dataset_intervals.catalogue
Layer: Core
Purpose: Combine clean source records into a deterministic component catalogue.
Contract: Pure functions; no filesystem, network, clock, or adapter imports.
          Keep component releases separate. Restrict dated evidence to the
          supplied study date. Undated discoveries remain explicitly unresolved.
          Availability bounds are not exact publication dates or interval starts.
"""


def build_catalogue(records, study_date):
    # Phase 1: Group independently identified component releases.
    groups = _group_components(records)

    # Phase 2: Select evidence within the fixed study horizon.
    return _catalogue_rows(groups, study_date.isoformat())


def requests_within_horizon(requests, study_date):
    cutoff = study_date.isoformat()
    eligible = []

    for request in requests:
        published_date = request.get("date")

        if published_date and published_date > cutoff:
            continue

        eligible.append(request)

    return eligible


def _group_components(records):
    groups = {}

    for record in records:
        identity = (record["release"], record["component"])
        groups.setdefault(identity, []).append(record)

    return groups


def _catalogue_rows(groups, cutoff):
    rows = []

    for identity, records in sorted(groups.items()):
        eligible = _eligible_records(records, cutoff)
        urls = _values(eligible, "download_url")

        if not urls:
            continue

        row = _catalogue_row(identity, eligible, urls)
        rows.append(row)

    return rows


def _eligible_records(records, cutoff):
    eligible = []

    for record in records:
        available_by = record["available_by"]

        if available_by and available_by > cutoff:
            continue

        eligible.append(record)

    return eligible


def _catalogue_row(identity, records, urls):
    dated = [record for record in records if record["available_by"]]
    selected = _earliest_evidence(dated)
    announcement_date = _announcement_date(dated)
    checksum_urls = _values(records, "checksum_url")
    date_note = _date_note(selected["date_basis"])

    return {
        "release": identity[0],
        "component": identity[1],
        "download_urls": ";".join(urls),
        "checksum_urls": ";".join(checksum_urls),
        "sha256": "",
        "announcement_date": announcement_date,
        "available_by": selected["available_by"],
        "date_basis": selected["date_basis"],
        "evidence_urls": selected["evidence_url"],
        "evidence_files": selected["evidence_file"],
        "notes": date_note,
    }


def _announcement_date(dated):
    announcement_kinds = ("data_announcement", "release_announcement_assumed")
    announcements = [record for record in dated if record["date_basis"] in announcement_kinds]
    announcement_dates = _values(announcements, "available_by")

    if not announcement_dates:
        return ""

    return announcement_dates[0]


def _earliest_evidence(records):
    if not records:
        return {
            "available_by": "",
            "date_basis": "unresolved",
            "evidence_url": "",
            "evidence_file": "",
        }

    ordered = sorted(records, key=lambda record: (
        record["available_by"], record["date_basis"], record["evidence_url"], record["evidence_file"],
    ))

    return ordered[0]


def _values(records, field):
    distinct_values = {record[field] for record in records if record[field]}

    return sorted(distinct_values)


def _date_note(kind):
    match kind:
        case "data_announcement":
            return "Official data announcement names this component; earlier availability is not excluded."

        case "release_announcement_assumed":
            return (
                "Release-level announcement; applying its date to this component is an explicit study assumption. "
                "Individual component publication and exact first availability are not established."
            )

        case "software_release":
            return "Dated software release or its source README explicitly names the component; availability bound only."

        case "public_usage_report":
            return "External report names a component directory or explicitly reports its download; availability bound only."

        case "archived_listing":
            return "Archive capture lists this component; capture date is an availability bound, not an interval start."

        case "maintainer_comment":
            return "Maintainer availability statement explicitly names this component; earlier availability is not excluded."

        case _:
            return "No qualifying historical date evidence within the study horizon."
