"""
Unit: exomiser.dataset_intervals.intervals
Layer: Core
Purpose: Build a processing plan of half-open genome/phenotype dataset intervals.
Contract: Receive dated, validated component records. For each assembly, update
          components on their assigned publication dates and carry the other
          component forward. Equal dates define a daily study state, not proof of
          joint publication. Keep every resource in the plan, including versions
          superseded on the same day. End the final interval at the day after the
          fixed study date. Include URLs, dating decisions and estimate flags.
          Pure functions; no I/O or current-clock access.
"""

from datetime import date, timedelta


DOCUMENTED_BASES = {"data_announcement", "software_release", "maintainer_comment",
                    "public_usage_report", "archived_listing"}


def documented_plan(rows, study_date):
    """Use demonstrated availability bounds, never interpolated release dates."""
    retained, excluded = [], []

    for row in rows:
        available = row.get("available_by")

        if not available or row["date_basis"] not in DOCUMENTED_BASES:
            excluded.append({"release": row["release"], "component": row["component"],
                             "reason": "component_availability_not_documented", "date_basis": row["date_basis"]})
            continue

        if date.fromisoformat(available).isoformat() != available:
            raise ValueError("Component availability must be a canonical ISO date")

        if available > study_date.isoformat():
            excluded.append({"release": row["release"], "component": row["component"],
                             "reason": "component_availability_after_study_date", "available_by": available,
                             "date_basis": row["date_basis"]})
            continue

        retained.append({**row, "estimated_publication_date": row["publication_date"],
                         "publication_date": available, "availability_verified": True,
                         "publication_method": "documented_availability_bound",
                         "publication_is_estimate": row["date_basis"] != "data_announcement"})

    plan = build_plan(retained, study_date)
    plan.update(dating_policy="Each component enters at its documented available-by date. Interpolated dates are not used.",
                constraint_policy="Never replace a newer component with an older one documented later.",
                pairing_policy="At each documented boundary use the newest demonstrated genome and phenotype versions; carry unchanged components forward.",
                estimate_warning="Availability bounds establish presence by that date, not the exact first release date; earlier availability may be unrecorded.",
                excluded_resources=excluded)

    return plan


def build_plan(rows, study_date):
    # Phase 1: Bind each component identity to its download and dating evidence.
    resources = _resources(rows)

    # Phase 2: Compute and validate one chronological timeline per assembly.
    end_exclusive = (study_date + timedelta(days=1)).isoformat()
    timelines = []

    for assembly in ("hg19", "hg38"):
        timelines.extend(_timeline(resources, assembly, end_exclusive))

    _validate_timelines(timelines, resources, end_exclusive)

    # Phase 3: Save explicit policies and retain resources without a patient window.
    return _plan(resources, timelines, study_date, end_exclusive)


def processing_inputs(plan):
    """Attach the already validated sources without changing interval order."""
    prepared = []

    for interval in plan["intervals"]:
        prepared.append(interval | {
            "genome": plan["resources"][interval["genome_resource"]],
            "phenotype": plan["resources"][interval["phenotype_resource"]],
        })

    return prepared


def _resources(rows):
    resources = {}

    for row in rows:
        identity = row["component"] + ":" + row["release"]
        resource = dict(row)
        resource["download_urls"] = row["download_urls"].split(";")
        resource["checksum_urls"] = list(filter(None, row["checksum_urls"].split(";")))
        resources[identity] = resource

    return resources


def _timeline(resources, assembly, end_exclusive):
    events = {}

    for identity, resource in resources.items():
        if resource["component"] not in (assembly, "phenotype"):
            continue

        boundary = resource["publication_date"]

        if boundary >= end_exclusive:
            continue

        events.setdefault(boundary, []).append(identity)

    current = {}
    previous_boundary = None
    previous_estimated = False
    intervals = []

    for boundary, updates in sorted(events.items()):
        changed = dict(current)

        for identity in sorted(updates, key=lambda item: resources[item]["release"]):
            component = resources[identity]["component"]

            if component not in changed or resources[identity]["release"] > resources[changed[component]]["release"]:
                changed[component] = identity

        if changed == current:
            continue

        estimated = any(resources[identity]["publication_is_estimate"] for identity in changed.values()
                        if identity not in current.values())

        if previous_boundary is not None and assembly in current and "phenotype" in current:
            intervals.append(_interval(assembly, current, previous_boundary, boundary, previous_estimated, estimated))

        current = changed
        previous_boundary = boundary
        previous_estimated = estimated

    if previous_boundary is not None and assembly in current and "phenotype" in current:
        intervals.append(_interval(assembly, current, previous_boundary, end_exclusive, previous_estimated, False))

    return intervals


def _interval(assembly, current, start, end, start_estimated, end_estimated):
    return {
        "id": assembly + "_" + start,
        "assembly": assembly,
        "start_inclusive": start,
        "end_exclusive": end,
        "genome_resource": current[assembly],
        "phenotype_resource": current["phenotype"],
        "start_is_estimate": start_estimated,
        "end_is_estimate": end_estimated,
    }


def _validate_timelines(intervals, resources, end_exclusive):
    for assembly in ("hg19", "hg38"):
        timeline = [interval for interval in intervals if interval["assembly"] == assembly]

        if not timeline or timeline[-1]["end_exclusive"] != end_exclusive:
            raise _error("No complete dataset timeline reaches the study horizon.", assembly)

        previous_end = None

        for interval in timeline:
            start = interval["start_inclusive"]
            end = interval["end_exclusive"]

            if start >= end or (previous_end is not None and start != previous_end):
                raise _error("Dataset intervals overlap, contain a gap or have nonpositive duration.", assembly)

            for field in ("genome_resource", "phenotype_resource"):
                resource = resources[interval[field]]

                if resource["publication_date"] > start or not resource["download_urls"]:
                    raise _error("An interval uses a future or unsourced component.", assembly)

            previous_end = end


def _plan(resources, intervals, study_date, end_exclusive):
    used = {interval[field] for interval in intervals for field in ("genome_resource", "phenotype_resource")}

    return {
        "schema": 1,
        "study_date": study_date.isoformat(),
        "end_exclusive": end_exclusive,
        "dating_policy": "Announcements, then dated software/maintainer availability, then release-month estimates calibrated by up to four nearest anchors of the same component.",
        "constraint_policy": "Publication dates are nondecreasing with component version; estimates cannot exceed documented availability or the study date.",
        "pairing_policy": "At each boundary use the newest assigned genome and phenotype versions; carry unchanged components forward.",
        "same_day_policy": "Use the highest component version on a shared day; retain all resources for normalization. Equal dates do not establish joint publication.",
        "coverage_policy": "Cases before an assembly's first complete interval are outside its supported timeline.",
        "estimate_warning": "Estimated boundaries are reproducible study assumptions, not established first-publication dates or proof of absence of case-derived evidence.",
        "resources": resources,
        "intervals": intervals,
        "resources_without_patient_interval": sorted(set(resources) - used),
    }


def _error(message, assembly):
    return ValueError({"code": "dataset_intervals_invalid", "message": message, "context": {"assembly": assembly}})
