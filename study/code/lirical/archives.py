"""Extract owned ZIP contents; reject ambiguous names and clean partial writes."""

import shutil
import stat
from pathlib import Path, PurePosixPath
from zipfile import ZipFile

from common import files, verification
from .operations import workspace


def extract(source, destination, *, selected=None):
    destination = Path(destination).absolute()

    if destination.resolve() != destination:
        raise ValueError("Extraction destination contains a link or junction")

    checksum = verification.identity(source)["sha256"]

    with ZipFile(source) as archive:
        members = _members(archive, selected)
        names = {item.filename for item in members}

        if destination.exists():
            found = set()

            for path in destination.rglob("*"):
                if path.is_symlink() or path.is_junction():
                    raise ValueError("Extraction contains a link or junction")

                if path.is_file():
                    found.add(path.relative_to(destination).as_posix())

            if found != names | {"extraction.json"}:
                raise ValueError("Extraction contains missing or unexpected files")

            record = files.read_json(destination / "extraction.json")

            if record["source_sha256"] != checksum or set(record["files"]) != names:
                raise ValueError("Extraction belongs to different source bytes")

            for name, identity in record["files"].items():
                if files.digest(destination / name) != identity["sha256"]:
                    raise ValueError("Extracted resource changed: " + name)

            return

        files.require_space(destination, sum(item.file_size for item in members))

        with workspace(destination.parent, "extract-") as work:
            prepared = work / "ready"
            prepared.mkdir()
            inventory = {}

            for item in members:
                target = prepared / item.filename
                target.parent.mkdir(parents=True, exist_ok=True)

                with archive.open(item) as reading, target.open("wb") as writing:
                    shutil.copyfileobj(reading, writing, 4 * 2**20)

                if target.stat().st_size != item.file_size:
                    raise ValueError("Incomplete ZIP member")

                inventory[item.filename] = {"sha256": files.digest(target), "bytes": item.file_size}

            files.write_json(prepared / "extraction.json", {"source_sha256": checksum, "files": inventory})
            prepared.rename(destination)


def _members(archive, selected):
    members, seen = [], set()
    reserved = {"CON", "PRN", "AUX", "NUL", *["COM" + str(i) for i in range(1, 10)], *["LPT" + str(i) for i in range(1, 10)]}

    for item in archive.infolist():
        path = PurePosixPath(item.filename)

        if (path.is_absolute() or ".." in path.parts or "\\" in item.filename or ":" in item.filename
                or path.as_posix() != item.filename.rstrip("/") or stat.S_ISLNK(item.external_attr >> 16)
                or any(part.endswith((".", " ")) or part.split(".")[0].upper() in reserved for part in path.parts)
                or path.as_posix() == "extraction.json"):
            raise ValueError("Unsafe ZIP member: " + item.filename)

        if item.is_dir():
            continue

        if item.filename.casefold() in seen:
            raise ValueError("Duplicate ZIP member: " + item.filename)

        seen.add(item.filename.casefold())

        if selected is None or item.filename in selected:
            members.append(item)

    if not members or (selected is not None and {item.filename for item in members} != set(selected)):
        raise ValueError("ZIP archive lacks required members")

    return members
