"""
Unit: exomiser.adapters.staging
Layer: Adapter
Purpose: Stage normalized native consumers without duplicating large compatible files.
Contract: Only link sources extracted into this attempt's workspace. Never link
          a borrowed raw archive. Publish converted files from temporary names.
"""

import hashlib
import os
import shutil
from pathlib import Path

from . import files


def destination(artifact, workspace, name=None):
    directory = workspace["work"] / "native" / (artifact["release"] + "_" + artifact["component"])
    directory.mkdir(parents=True, exist_ok=True)

    return directory / (name or artifact["files"][0]["name"])


def preserve(artifact, workspace):
    outputs = []

    for held in artifact["files"]:
        source = Path(held["path"]).resolve()

        if not source.is_relative_to(workspace["work"].resolve()):
            raise ValueError("Native staging source is outside the disposable workspace")

        target = destination(artifact, workspace, held["name"])

        if not target.exists():
            with files.atomic_file(target) as temporary:
                temporary.unlink(missing_ok=True)
                try:
                    os.link(source, temporary)
                except OSError:
                    shutil.copyfile(source, temporary)

        outputs.append(file_record(target))

    return result(artifact, outputs, "as_shipped")


def result(artifact, outputs, operation, **extra):
    return {"id": artifact["id"], "role": artifact["role"], "component": artifact["component"],
            "release": artifact["release"], "files": outputs, "source": artifact,
            "operation": operation, **extra}


def file_record(path):
    with Path(path).open("rb") as stream:
        checksum = hashlib.file_digest(stream, "sha256").hexdigest()

    return {"path": str(path), "name": Path(path).name, "bytes": Path(path).stat().st_size, "sha256": checksum}


def publish(temporary, destination):
    Path(temporary).replace(destination)

    return file_record(destination)
