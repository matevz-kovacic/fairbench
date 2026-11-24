"""Optional Windows maintenance; never invoked by a study or its disk guard.

Require an idle local Docker Desktop, compact its detached disk, and restart
Desktop even if compaction fails. No volumes, images or study files are deleted.
"""

import argparse
import os
from pathlib import Path
import shutil
import subprocess
import sys

from common import locking

from . import virtual_disk


def run(path=None):
    # Phase 1: Resolve the Windows disk before changing Docker's state.
    disk = _disk(path)

    with locking.exclusive(disk.with_suffix(".compact.lock")):
        _idle()
        before = disk.stat().st_size
        print(f"Docker disk: {before / 2**30:.1f} GiB. Stopping idle Docker Desktop.", flush=True)

        # Phase 2: Release the disk, compact it, and always attempt to restore Docker.
        _compact(disk)

        # Phase 3: Report actual reclaimed space, not the guest's virtual capacity.
        reclaimed = before - disk.stat().st_size
        free = shutil.disk_usage(disk).free
        print(f"Recovered {reclaimed / 2**30:.1f} GiB; Windows drive has {free / 2**30:.1f} GiB free.", flush=True)

    return 0


def _disk(path):
    if sys.platform != "win32":
        raise ValueError("This optional command is for Docker Desktop with WSL on Windows.")

    selected = Path(path) if path else Path(os.environ["LOCALAPPDATA"]) / "Docker/wsl/disk/docker_data.vhdx"

    if selected.name != "docker_data.vhdx" or not selected.is_file():
        raise ValueError("Docker data disk not found. For a relocated disk, pass --disk with its docker_data.vhdx path.")

    return selected.resolve(strict=True)


def _idle():
    endpoint = os.environ.get("DOCKER_HOST") or _command(["docker", "context", "inspect", "--format", "{{.Endpoints.docker.Host}}"])

    if not endpoint.startswith("npipe:////./pipe/"):
        raise ValueError("Select the local Docker Desktop context before compacting its disk.")

    if _command(["docker", "info", "--format", "{{.OperatingSystem}}"]) != "Docker Desktop":
        raise ValueError("The selected engine is not Docker Desktop.")

    if _command(["docker", "ps", "--quiet"]):
        raise ValueError("Containers are running. Finish or stop them before requesting compaction.")


def _compact(disk):
    failure = None

    try:
        _command(["docker", "desktop", "stop", "--timeout", "120"], timeout=150)
        _command(["wsl", "--terminate", "docker-desktop"])
        print("Compacting Docker disk; this can take several minutes.", flush=True)
        virtual_disk.compact(disk)

    except BaseException as error:
        failure = error
        raise

    finally:
        try:
            print("Starting Docker Desktop.", flush=True)
            _command(["docker", "desktop", "start", "--timeout", "120"], timeout=150)

        except Exception as error:
            if failure is None:
                raise

            failure.add_note("Docker restart also failed: " + str(error))


def _command(arguments, *, timeout=30):
    result = subprocess.run(arguments, capture_output=True, timeout=timeout, check=False)

    if result.returncode:
        detail = (result.stderr or result.stdout).decode("utf-8", errors="replace").replace("\x00", "").strip()
        raise RuntimeError("Command failed: " + " ".join(arguments) + ": " + detail)

    return result.stdout.decode("utf-8", errors="replace").strip()


def main(arguments=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--disk", type=Path, help="Relocated Docker docker_data.vhdx path")
    options = parser.parse_args(arguments)

    try:
        return run(options.disk)

    except (OSError, ValueError, RuntimeError, subprocess.TimeoutExpired) as error:
        print("Compaction: " + str(error), file=sys.stderr)

        for note in getattr(error, "__notes__", ()):
            print(note, file=sys.stderr)

        return 1


if __name__ == "__main__":
    raise SystemExit(main())
