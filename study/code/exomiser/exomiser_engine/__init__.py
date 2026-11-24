"""
Unit: exomiser.exomiser_engine
Layer: Orchestrator
Purpose: Acquire release metadata and freeze the Exomiser engine selection.
Contract: Accept the fixed study date and system data directory from the main
          coordinator; never read the clock or choose the shared data root.
          Coordinate the HTTP adapter, source and storage adapters, and
          pure selection logic. Own no I/O implementation or metadata validation.
          Follow all release pages and resolve the selected tag to a source
          commit. Reuse verified metadata on subsequent runs. Return the frozen
          selection and installed source directory to the parent coordinator.
          Save engine.json and acquire the selected source archive by commit.
          Verify and reuse its extracted files on subsequent runs. Prepare the
          selected executable and pinned historical decoder dependencies.
"""

from common import http
from ..adapters import files
from . import archives, runtime, selection, sources, storage


def initialize(study_date, data_directory, local_cache=None):
    # Phase 1: Prepare the evidence directory and verify any previous freeze.
    context = storage.prepare(study_date, data_directory)

    # Phase 2: Acquire and decode the complete release catalogue.
    releases, evidence = _collect_releases(context)

    # Phase 3: Select the stable engine and its CLI distribution for the cutoff.
    release = selection.select_release(releases, study_date)
    distribution = selection.select_distribution(release, study_date)

    # Phase 4: Resolve the source revision and save the reproducible selection.
    commit, tag_evidence = _resolve_commit(context, release)
    evidence.extend(tag_evidence)
    selected = storage.publish(context, release, distribution, commit, evidence)

    # Phase 5: Acquire and verify the selected source without changing the engine.
    source_directory = _acquire_source(context, release, commit)

    # Phase 6: Prepare runnable and historical-reader dependencies with verified reuse.
    cached = local_cache or {}
    execution = runtime.prepare(selected, context["root"], cached)

    return {"directory": context["root"], "manifest": context["root"] / "engine.json",
            "selection": selected, "source_directory": source_directory,
            "runtime": execution, "local_sources": cached}


def cleanup_plan(handle):
    return {"directories": [str(handle["directory"])], "manifest": str(handle["manifest"])}


def finalize(plan, data_root):
    for directory in plan["directories"]:
        files.remove_tree(directory, root=data_root)


def _acquire_source(context, release, commit):
    # Phase 1: Download or verify the source archive at its immutable commit URL.
    url = sources.source_archive_url(commit)
    destination = archives.download_path(context, commit)
    archive = http.download_file(url, destination)

    # Phase 2: Extract and publish the verified source, or verify its existing files.
    version = ".".join(str(part) for part in release["version"])
    return archives.install_source(context, commit, version, archive)


def _collect_releases(context):
    next_url = sources.release_catalogue_url()
    visited = set()
    releases = []
    evidence = []

    while next_url is not None:
        _check_request_budget(next_url, visited, limit=100)
        visited.add(next_url)

        snapshot, source_record = _fetch_metadata(context, next_url)
        page = sources.read_release_page(snapshot)
        releases.extend(page["releases"])
        evidence.append(source_record)
        next_url = page["next_url"]

    return releases, evidence


def _resolve_commit(context, release):
    next_url = sources.tag_reference_url(release)
    visited = set()
    evidence = []

    while next_url is not None:
        _check_request_budget(next_url, visited, limit=10)
        visited.add(next_url)

        snapshot, source_record = _fetch_metadata(context, next_url)
        target = sources.read_git_target(snapshot)
        evidence.append(source_record)

        if target["commit"] is not None:
            return target["commit"], evidence

        next_url = target["next_url"]

    raise ValueError({
        "code": "engine_commit_unresolved",
        "message": "The selected release tag did not resolve to a source commit.",
        "context": {"tag": release["tag"]},
    })


def _fetch_metadata(context, url):
    # Phase 1: Acquire or verify the saved API response through the HTTP adapter.
    path = storage.snapshot_path(context, url)
    snapshot = http.fetch_page(url, path)

    # Phase 2: Bind the response and receipt hashes to the engine evidence.
    source_record = storage.source_record(context, snapshot, url)

    return snapshot, source_record


def _check_request_budget(url, visited, limit):
    if url not in visited and len(visited) < limit:
        return

    raise ValueError({
        "code": "engine_source_limit",
        "message": "Metadata discovery repeated a URL or exceeded its request limit.",
        "context": {"url": url, "limit": limit, "completed_requests": len(visited)},
    })
