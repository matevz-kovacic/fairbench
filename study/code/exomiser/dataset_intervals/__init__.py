"""
Unit: exomiser.dataset_intervals
Layer: Orchestrator
Purpose: Acquire upstream evidence, assign publication dates and save dataset intervals.
Contract: Accept the study date and system data directory from the parent
          coordinator; never read the clock or choose the shared data root.
          Coordinate HTTP, source parsing, pure catalogue logic and persistence.
          No I/O implementation or source validation here. Return a handle with
          the directory, manifest and prepared intervals, including resource records.
          Discover follow-up pages from source contents. Reuse verified snapshots
          on later runs. Never consume the manually prepared review catalogue.
          Save date estimates for review, but schedule only documented component
          availability. Undocumented dates cannot establish a patient baseline.
          Patient experiments and dataset normalization remain subsequent stages.
"""

from collections import deque

from common import http
from ..adapters import files
from . import catalogue, dating, intervals, sources, storage


def cleanup_plan(handle):
    return {"directories": [str(handle["directory"])], "manifest": str(handle["manifest"])}


def finalize(plan, data_root):
    for directory in plan["directories"]:
        files.remove_tree(directory, root=data_root)


def initialize(study_date, data_directory):
    # Phase 1: Prepare the date-specific evidence directory and prior source freeze.
    context = storage.prepare(study_date, data_directory)

    # Phase 2: Discover and acquire the source graph through independent adapters.
    records, snapshots, missing, notes = _collect(context, study_date)

    # Phase 3: Retain date estimates and construct intervals from documented availability.
    rows = catalogue.build_catalogue(records, study_date)
    dated_rows = dating.assign_dates(rows, study_date)
    plan = intervals.documented_plan(dated_rows, study_date)

    # Phase 4: Publish the ready processing plan and its evidence manifest.
    storage.publish(context, dated_rows, plan, snapshots, missing, notes)

    # Phase 5: Supply the same plan directly to the parent coordinator.
    return {"directory": context["root"], "manifest": context["root"] / "manifest.json",
            "intervals": intervals.processing_inputs(plan)}


def _collect(context, study_date):
    pending = deque(sources.initial_requests())
    visited = set()
    records = []
    snapshots = []
    missing = []
    notes = []
    while pending:
        request = pending.popleft()
        identity = (request["kind"], request["url"])
        if identity in visited:
            continue
        visited.add(identity)
        _check_source_budget(visited)

        # Phase 1: Acquire a source or replay a recorded missing optional source.
        path = _acquire(context, request)
        if path is None:
            missing.append(request["url"])
            continue

        # Phase 2: Parse its records and schedule discovered source references.
        parsed = sources.read_source(path, request)
        records.extend(parsed["records"])
        snapshots.append(storage.source_record(context, path, request))
        notes.extend(parsed["notes"])
        pending.extend(catalogue.requests_within_horizon(parsed["requests"], study_date))

    return records, snapshots, missing, notes


def _acquire(context, request):
    if request["url"] in context["missing_sources"]:
        return None

    # Phase 1: Ask the transport adapter to save or verify the source snapshot.
    path = storage.snapshot_path(context, request)
    try:
        return http.fetch_page(request["url"], path)
    except ValueError as error:
        # Phase 2: Record an absent optional README; propagate all other failures.
        if sources.is_optional_missing(request, error):
            return None
        raise


def _check_source_budget(visited):
    if len(visited) <= 500:
        return
    raise ValueError({
        "code": "catalogue_source_limit", "message": "Source discovery exceeded its bounded request budget.",
        "context": {"limit": 500},
    })
