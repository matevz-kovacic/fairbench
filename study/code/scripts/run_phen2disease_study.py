"""Run an experiment from frozen project code while the working tree evolves."""

import argparse
import hashlib
import json
import os
import shutil
import signal
import subprocess
import sys
import tempfile
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
PACKAGES = ("common", "patients", "measurements", "phen2disease")
sys.path.insert(0, str(ROOT))

from phen2disease import configuration


def freeze(source, results):
    source = Path(source).resolve()
    results = Path(results).resolve()
    destination = results / "implementation"
    results.mkdir(parents=True, exist_ok=True)

    if destination.exists():
        verify(destination)

        return destination

    if (results / "run.json").exists() or (results / "manifest.json").exists():
        raise ValueError("Existing results were started without frozen code; clear this old run directory before starting a clean run")

    with tempfile.TemporaryDirectory(prefix="freeze-", dir=results) as temporary:
        prepared = Path(temporary) / "implementation"
        prepared.mkdir()

        for name in PACKAGES:
            shutil.copytree(source / name, prepared / name,
                            ignore=shutil.ignore_patterns("__pycache__", "*.pyc", "test_*.py"))

        pins = source / "configs" / "manifest.yaml"

        if pins.exists():
            (prepared / "configs").mkdir()
            shutil.copyfile(pins, prepared / "configs" / "manifest.yaml")

        record = {"schema": 1, "common_data_contract": "prepared-inputs-signed-v2",
                  "python": sys.version, "files": _inventory(prepared)}
        (prepared / "freeze.json").write_text(json.dumps(record, indent=2, sort_keys=True) + "\n", encoding="utf-8")
        verify(prepared)
        prepared.rename(destination)

    return destination


def verify(directory):
    directory = Path(directory)
    record = json.loads((directory / "freeze.json").read_text(encoding="utf-8"))

    if record.get("common_data_contract") != "prepared-inputs-signed-v2":
        raise ValueError("This frozen run predates signed phenotype inputs. "
                         "Keep the old run unchanged and choose a new --results directory for corrected inputs.")

    if record.get("schema") != 1 or record["files"] != _inventory(directory):
        raise ValueError("Frozen experiment code changed")

    if record["python"] != sys.version:
        raise ValueError("Resume requires the Python version recorded in the frozen experiment")


def _inventory(directory):
    result = {}

    for path in sorted(directory.rglob("*")):
        if path.is_symlink() or path.is_junction():
            raise ValueError("Frozen experiment code cannot contain links or junctions")

        if path.is_file() and path != directory / "freeze.json":
            with path.open("rb") as stream:
                result[path.relative_to(directory).as_posix()] = hashlib.file_digest(stream, "sha256").hexdigest()

    return result


def main(arguments=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data-root", type=Path, help="Defaults to the data root in phen2disease/profile.yaml.")
    parser.add_argument("--results", type=Path, help="Defaults to results/phen2disease/<study date>.")
    parser.add_argument("--deep-inspection", action="store_true", help="Developer validation; omitted in routine studies.")
    parser.add_argument("--snapshot", action="append", default=[])
    parser.add_argument("--patient", action="append", default=[])
    arguments = parser.parse_args(arguments)
    settings = configuration.read_settings(ROOT / "phen2disease" / "profile.yaml")
    data = (arguments.data_root or settings["data_root"]).resolve()
    results = (arguments.results or ROOT / "results" / "phen2disease" / settings["study_date"].isoformat()).resolve()
    implementation = freeze(ROOT, results)
    command = [sys.executable, "-B", "-m", "phen2disease", "--data-root", str(data), "--results", str(results)]

    for name in ("snapshot", "patient"):
        for value in getattr(arguments, name):
            command.extend(("--" + name, value))

    if arguments.deep_inspection:
        command.append("--deep-inspection")

    return execute(command, implementation)


def execute(command, directory):
    process = subprocess.Popen(command, cwd=directory, env={**os.environ, "PYTHONHASHSEED": "0"}, start_new_session=os.name != "nt")
    previous = signal.signal(signal.SIGTERM, signal.default_int_handler)

    try:
        return process.wait()

    except KeyboardInterrupt:
        # Windows delivers console interrupts to both processes. Containers need forwarding.
        if os.name != "nt" and process.poll() is None:
            try:
                os.killpg(process.pid, signal.SIGINT)

            except ProcessLookupError:
                pass

        return process.wait()

    finally:
        signal.signal(signal.SIGTERM, previous)


if __name__ == "__main__":
    raise SystemExit(main())
