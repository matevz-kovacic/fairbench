"""
Unit: exomiser.dataset_processing.storage
Layer: Adapter
Purpose: Own per-attempt workspaces, persistent reports and unconditional cleanup.
Contract: Do not load or revalidate initialization artifacts. Only manage files
          below the supplied processing directory. Keep reports outside work.
          Delete only an owned, contained workspace on success or failure;
          refuse symlinks and junctions. Failure recording never replaces the
          processing exception. Each attempt has a fresh identity; no stale reuse.
"""

import json
import hashlib
import re
import shutil
import traceback
from pathlib import Path
from uuid import uuid4
from datetime import datetime, timezone

from .. import serialization
from ..adapters import files


def prepare_workspace(data_directory, interval):
    # Phase 1: Create a fresh attempt beneath the supplied processing directory.
    root = Path(data_directory).resolve()
    attempt = uuid4().hex
    workspace = {
        "root": root,
        "attempt": attempt,
        "interval_id": interval["id"],
        "work": root / "work" / attempt,
        "reports": root / "reports" / attempt,
        "downloads": root / "downloads",
    }

    # Phase 2: Mark ownership before any worker receives the workspace.
    created_work = False

    try:
        _check_paths(workspace)
        workspace["work"].mkdir(parents=True, exist_ok=False)
        created_work = True
        workspace["reports"].mkdir(parents=True, exist_ok=False)
        _write_json(workspace["work"] / "owner.json", _owner(workspace))
        _write_json(workspace["reports"] / "implementation.json", _implementation())

    except BaseException as error:
        # This allocation owns the new directory even if its marker could not be written.
        if created_work:
            try:
                _check_paths(workspace)
                _check_tree(workspace["work"], workspace)
                shutil.rmtree(workspace["work"])

            except Exception as cleanup_error:
                error.add_note("Partial workspace cleanup also failed: " + str(cleanup_error))

        if isinstance(error, OSError):
            raise _error("processing_workspace_failed", "Cannot prepare the workspace.", workspace) from error

        raise

    return workspace


def save_report(workspace, interval, engine, report, *, deep_inspection=True):
    # Phase 1: Preserve the supplied context and completed inspection evidence.
    record = {
        "schema": 1,
        "status": "inspection_passed" if deep_inspection else "normalization_passed",
        "owner": _owner(workspace),
        "interval": interval,
        "engine_selection": engine["selection"],
        "runtime": engine.get("runtime", {}).get("identity"),
        "inspection": report,
    }

    # Phase 2: Publish the report outside the disposable working directory.
    _write_json(workspace["reports"] / "report.json", record)


def save_normalization(workspace, normalized):
    _write_json(workspace["reports"] / "normalization.json", normalized)


def record_phase(workspace, phase, reporter=None):
    record = {"phase": phase, "interval": workspace["interval_id"],
              "utc": datetime.now(timezone.utc).isoformat()}
    _write_json(workspace["reports"] / "phase.json", record)
    if reporter is not None:
        reporter.update("measurements", stage=phase, snapshot=workspace["interval_id"])

    else:
        print(workspace["interval_id"] + ": " + phase + " -> " + str(workspace["reports"]), flush=True)


def record_failure(workspace, error):
    # Phase 1: Save failure diagnostics without hiding the processing failure.
    try:
        _write_json(workspace["reports"] / "failure.json", {
            "schema": 1,
            "status": "failed",
            "owner": _owner(workspace),
            "exception_type": type(error).__name__,
            "exception": str(error),
            "traceback": "".join(traceback.format_exception(error)),
        })

    except Exception as diagnostic_error:
        error.add_note("Could not save processing diagnostics: " + str(diagnostic_error))


def remove_workspace(workspace):
    # Phase 1: Verify containment and ownership before deletion.
    _authorize_cleanup(workspace)

    # Phase 2: Remove only this attempt's working directory; retain reports.
    try:
        shutil.rmtree(workspace["work"])

    except OSError as error:
        raise _error("processing_cleanup_failed", "Cannot remove the working directory.", workspace) from error


def _authorize_cleanup(workspace):
    _check_paths(workspace)
    owner = _read_json(workspace["work"] / "owner.json")
    if owner != _owner(workspace):
        raise _error("processing_cleanup_refused", "Workspace ownership differs.", workspace)

    _check_tree(workspace["work"], workspace)


def cleanup(workspace, failure=None):
    """A cleanup failure is secondary to an existing processing failure."""
    try:
        remove_workspace(workspace)
        _write_json(workspace["reports"] / "cleanup.json", {
            "owner": _owner(workspace), "status": "removed",
        })

    except Exception as error:
        if failure is None:
            record_failure(workspace, error)
            raise

        failure.add_note("Working-data cleanup also failed: " + str(error))
        record_failure(workspace, failure)


def discard_reports(workspace, failure=None):
    """Remove this attempt's disposable diagnostics after their status is saved."""
    try:
        _check_paths(workspace)
        _check_tree(workspace["reports"], workspace)
        shutil.rmtree(workspace["reports"])

    except Exception as error:
        if failure is None:
            raise

        failure.add_note("Diagnostic cleanup also failed: " + str(error))


def _check_paths(workspace):
    root = workspace["root"]
    attempt = workspace["attempt"]

    if not root.is_absolute() or re.fullmatch(r"[0-9a-f]{32}", attempt) is None:
        raise _error("processing_path_invalid", "Invalid workspace identity.", workspace)

    for field, directory in (("work", "work"), ("reports", "reports")):
        expected = root / directory / attempt
        path = workspace[field]

        if path != expected or path.resolve() != expected:
            raise _error("processing_path_invalid", "Workspace path leaves its owned directory.", workspace)

        for ancestor in (root, root / directory, path):
            _reject_link(ancestor, workspace)


def _check_tree(root, workspace):
    pending = [root]

    while pending:
        directory = pending.pop()

        for path in directory.iterdir():
            _reject_link(path, workspace)

            if path.is_dir():
                pending.append(path)


def _reject_link(path, workspace):
    if path.is_symlink() or path.is_junction():
        raise _error("processing_path_invalid", "Workspace links and junctions are not allowed.", workspace)


def _owner(workspace):
    return {"attempt": workspace["attempt"], "interval_id": workspace["interval_id"]}


def _implementation():
    from common.fingerprints import inventory
    root = Path(__file__).parents[2]
    return {"algorithm": "sha256", "files": inventory(root, ("exomiser",))}


def _write_json(path, value):
    try:
        text = serialization.json_text(value)
        with files.atomic_file(path) as temporary:
            temporary.write_text(text, encoding="utf-8", newline="\n")

    except (OSError, TypeError, ValueError) as error:
        raise ValueError({
            "code": "processing_report_failed",
            "message": "Cannot publish processing evidence.",
            "context": {"path": str(path)},
        }) from error


def _read_json(path):
    try:
        record = json.loads(path.read_text(encoding="utf-8"))

    except (OSError, ValueError) as error:
        raise ValueError({
            "code": "processing_cleanup_refused",
            "message": "Cannot verify saved ownership or success evidence.",
            "context": {"path": str(path)},
        }) from error

    if not isinstance(record, dict):
        raise ValueError({
            "code": "processing_cleanup_refused",
            "message": "Saved ownership or success evidence must be an object.",
            "context": {"path": str(path)},
        })

    return record


def _error(code, message, workspace):
    return ValueError({"code": code, "message": message, "context": {"attempt": workspace["attempt"]}})
