"""
Unit: exomiser.exomiser_engine.archives
Layer: Adapter
Purpose: Install and verify the selected Exomiser source archive locally.
Contract: Own archive and filesystem operations; perform no network requests and
          import no other adapters. Extract below source/<commit>.tmp, record file
          hashes in source.json, then rename to source/<commit>. Reject unsafe
          archive paths and links. Verify installed files before reuse. Archive
          SHA-256 is an observed checksum, not a publisher-provided checksum.
          Raise ValueError({code, message, context}) on boundary failures.
"""

import hashlib
import json
import shutil
from pathlib import Path, PurePosixPath
from zipfile import BadZipFile, ZipFile


def download_path(context, commit):
    return context["root"] / "downloads" / ("source-" + commit + ".zip")


def install_source(context, commit, version, archive):
    # Phase 1: Verify an existing installation or prepare a temporary destination.
    destination = context["root"] / "source" / commit
    manifest_path = context["root"] / "source.json"
    archive_digest = _digest(archive)

    if _reuse_source(destination, manifest_path, commit, version, archive_digest):
        return destination

    # Phase 2: Extract validated entries and check the expected project structure.
    temporary = _prepare_temporary(destination)
    files = _extract_source(archive, temporary)
    _check_project(files, archive)

    # Phase 3: Record hashes before publishing the completed source directory.
    manifest = _source_manifest(context, commit, version, archive, archive_digest, files)
    _publish_source(temporary, destination, manifest_path, manifest)

    return destination


def _reuse_source(destination, manifest_path, commit, version, archive_digest):
    if not destination.exists():
        return False

    manifest = _read_manifest(manifest_path)
    expected_identity = (commit, version, archive_digest)
    recorded_identity = (manifest.get("commit"), manifest.get("version"), manifest.get("archive_sha256"))

    if manifest.get("schema") != 1 or recorded_identity != expected_identity:
        raise _error("engine_source_conflict", "Existing source belongs to a different acquisition.", destination)

    files = manifest.get("files")

    if not isinstance(files, dict) or not files:
        raise _error("engine_source_invalid", "Source manifest lacks its file inventory.", manifest_path)

    _check_project(files, manifest_path)

    for relative, expected_digest in files.items():
        path = _safe_path(destination, relative)

        if _digest(path) != expected_digest:
            raise _error("engine_source_changed", "An installed source file has changed.", path)

    actual_files = _installed_files(destination)

    if actual_files != set(files):
        raise _error("engine_source_changed", "Installed source file inventory has changed.", destination)

    return True


def _installed_files(destination):
    try:
        return {path.relative_to(destination).as_posix() for path in destination.rglob("*") if path.is_file()}

    except OSError as error:
        raise _error("engine_source_unreadable", "Cannot inventory installed source files.", destination) from error


def _prepare_temporary(destination):
    temporary = destination.with_name(destination.name + ".tmp")
    source_root = destination.parent.resolve()

    if temporary.is_symlink() or temporary.resolve().parent != source_root:
        raise _error("engine_source_path_invalid", "Temporary source path escapes its directory.", temporary)

    try:
        destination.parent.mkdir(parents=True, exist_ok=True)

        if temporary.exists():
            shutil.rmtree(temporary)

        temporary.mkdir()

    except OSError as error:
        raise _error("engine_source_prepare_failed", "Cannot prepare temporary source extraction.", temporary) from error

    return temporary


def _extract_source(archive, temporary):
    try:
        with ZipFile(archive) as source:
            entries = _source_entries(source, temporary)
            files = _copy_entries(source, entries)

    except (OSError, BadZipFile, RuntimeError, NotImplementedError) as error:
        raise _error("engine_source_extract_failed", "Cannot extract the source archive.", archive) from error

    return files


def _source_entries(source, temporary):
    entries = []
    roots = set()
    names = set()

    for member in source.infolist():
        parts = PurePosixPath(member.filename).parts

        if not parts or ".." in parts or "\\" in member.filename or ":" in member.filename:
            raise _error("engine_source_path_invalid", "Unsafe source archive entry.", member.filename)

        if PurePosixPath(member.filename).is_absolute() or (member.external_attr >> 16) & 0o170000 == 0o120000:
            raise _error("engine_source_path_invalid", "Absolute paths and symbolic links are unsupported.", member.filename)

        roots.add(parts[0])

        if member.is_dir():
            continue

        if len(parts) < 2:
            raise _error("engine_source_invalid", "Expected a source archive with one project root.", member.filename)

        relative = PurePosixPath(*parts[1:]).as_posix()
        identity = relative.casefold()

        if identity in names:
            raise _error("engine_source_invalid", "Duplicate source archive path.", relative)

        names.add(identity)
        target = _safe_path(temporary, relative)
        entries.append((member, relative, target))

    if len(roots) != 1 or not entries:
        raise _error("engine_source_invalid", "Expected exactly one nonempty project root.", temporary)

    return entries


def _copy_entries(source, entries):
    files = {}

    for member, relative, target in entries:
        target.parent.mkdir(parents=True, exist_ok=True)

        with source.open(member) as incoming, target.open("wb") as outgoing:
            shutil.copyfileobj(incoming, outgoing)

        files[relative] = _digest(target)

    return files


def _safe_path(root, relative):
    if not isinstance(relative, str):
        raise _error("engine_source_path_invalid", "Expected a relative source filename.", root)

    path = root / relative
    resolved_root = root.resolve()

    if Path(relative).is_absolute() or ".." in Path(relative).parts or not path.resolve().is_relative_to(resolved_root):
        raise _error("engine_source_path_invalid", "Source path escapes its directory.", path)

    if path.is_symlink():
        raise _error("engine_source_path_invalid", "Installed source must not be a symbolic link.", path)

    return path


def _check_project(files, path):
    required = {"pom.xml", "exomiser-cli/pom.xml", "exomiser-core/pom.xml"}

    if not required.issubset(files):
        raise _error("engine_source_invalid", "Source archive lacks the expected Exomiser modules.", path)


def _source_manifest(context, commit, version, archive, archive_digest, files):
    return {
        "schema": 1,
        "stage": "source_acquired",
        "study_date": context["study_date"],
        "version": version,
        "commit": commit,
        "directory": "source/" + commit,
        "archive": archive.relative_to(context["root"]).as_posix(),
        "archive_sha256": archive_digest,
        "checksum_basis": "Observed download; not a publisher-provided source checksum.",
        "selection_sha256": _digest(context["root"] / "engine.json"),
        "receipt_sha256": _digest(archive.with_name(archive.name + ".download.json")),
        "files": files,
    }


def _publish_source(temporary, destination, manifest_path, manifest):
    manifest_temporary = manifest_path.with_name(manifest_path.name + ".tmp")
    text = json.dumps(manifest, indent=2, sort_keys=True) + "\n"

    if temporary.resolve().parent != destination.parent.resolve():
        raise _error("engine_source_path_invalid", "Source publication must stay within its source directory.", destination)

    try:
        manifest_temporary.write_text(text, encoding="utf-8", newline="\n")
        manifest_temporary.replace(manifest_path)
        temporary.rename(destination)

    except OSError as error:
        raise _error("engine_source_publish_failed", "Cannot publish the source installation.", destination) from error


def _read_manifest(path):
    try:
        manifest = json.loads(path.read_text(encoding="utf-8"))

    except (OSError, UnicodeError, ValueError) as error:
        raise _error("engine_source_manifest_unreadable", "Cannot read the source manifest.", path) from error

    if not isinstance(manifest, dict):
        raise _error("engine_source_manifest_invalid", "Expected a source manifest object.", path)

    return manifest


def _digest(path):
    try:
        with path.open("rb") as stream:
            digest = hashlib.file_digest(stream, "sha256")

    except OSError as error:
        raise _error("engine_source_unreadable", "Cannot read source artifact bytes.", path) from error

    return digest.hexdigest()


def _error(code, message, path):
    return ValueError({"code": code, "message": message, "context": {"path": str(path)}})
