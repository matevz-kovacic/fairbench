"""
Unit: original_benchmarks.exomiser.engine.native
Layer: Adapter
Purpose: Execute the original CLI and own each batch's process and scratch data.
Contract: Unmodified original packets and native preset; no replacement scorer.
          Always stop the child and clean its workspace on failure/interruption.
"""

from contextlib import contextmanager
from pathlib import Path
import subprocess
import time

from common import files

from .. import acquisition
from . import output as capture


@contextmanager
def evaluate(engine, patients, identifiers, directory, reporter, log):
    with acquisition.workspace(directory, "native-") as work:
        # Phase 1: Copy exact inputs to simple safe paths for the CLI batch parser.
        inputs = work / "inputs"
        inputs.mkdir()
        output = work / "output"
        output.mkdir()

        for index, identifier in enumerate(identifiers):
            files.copy_atomic(patients.directory / "inputs" / (identifier + ".json"), inputs / (str(index) + ".json"))

        properties = work / "application.properties"
        properties.write_text(configuration(engine), encoding="utf-8")
        commands = [f"--sample inputs/{index}.json --preset phenotype-only --output-format JSON "
                    f"--output-directory output --output-filename {index}-exomiser" for index in range(len(identifiers))]
        (work / "batch.txt").write_text("\n".join(commands) + "\n", encoding="utf-8")
        arguments = [engine["java"], "-Xmx6g", "-XX:ActiveProcessorCount=2", "-Dspring.config.location=" + str(properties),
                     "-jar", engine["jar"], "--batch", "batch.txt"]

        # Phase 2: Run the original executable and retain its diagnostics outside scratch.
        capture_log = log.with_suffix(".capture.log")

        with capture.capture(output, len(identifiers), capture_log) as collector:
            receipt = _run(arguments, work, identifiers, reporter, log, collector=collector,
                           snapshot=engine.get("snapshot_id", "2406"))
            capture.finish(collector, capture_log)

            # Phase 3: Expose compact native scores only during the owned workspace lifetime.
            paths = dict(zip(identifiers, capture.paths(output, len(identifiers))))

            if any(not path.is_file() for path in paths.values()):
                raise ValueError("Original CLI did not return every requested patient")

            receipts = [files.read_json(path)["native_output"] for path in paths.values()]
            receipt["output_capture"] = {"raw_json_written_to_disk": False,
                                         "native_bytes": sum(row["bytes"] for row in receipts),
                                         "retained_bytes": sum(path.stat().st_size for path in paths.values())}
            files.write_json(log.with_suffix(".json"), receipt)

            yield paths, receipt


def _property(value):
    return Path(value).as_posix().replace("\\", "\\\\").replace(":", "\\:")


def configuration(engine):
    if "normalized_properties" in engine:
        return engine["normalized_properties"] + "spring.cache.type=none\n"

    return ("exomiser.data-directory=" + _property(engine["data_directory"]) + "\n"
            "exomiser.hg19.data-version=2406\nexomiser.phenotype.data-version=2406\n"
            "exomiser.phenotype.data-directory=" + _property(engine["phenotype_directory"]) + "\n"
            "spring.cache.type=none\nlogging.level.com.zaxxer.hikari=ERROR\n")


def _run(arguments, work, identifiers, reporter, log, *, collector=None, snapshot="2406"):
    started = time.monotonic()
    deadline = started + 14400
    log.parent.mkdir(parents=True, exist_ok=True)

    with log.open("wb") as output:
        process = subprocess.Popen(arguments, cwd=work, stdout=output, stderr=subprocess.STDOUT)

        try:
            while process.poll() is None:
                if collector is not None and collector.poll() not in (None, 0):
                    raise ValueError("Native output capture failed; see " + str(log.with_suffix(".capture.log")))

                if time.monotonic() >= deadline:
                    raise TimeoutError("Original Exomiser batch exceeded four hours")

                _progress(work / "output", identifiers, reporter, snapshot)

                try:
                    process.wait(timeout=1)

                except subprocess.TimeoutExpired:
                    continue

        finally:
            if process.poll() is None:
                process.kill()

            process.wait()

    receipt = {"arguments": arguments, "exit_code": process.returncode, "seconds": time.monotonic() - started,
               "patient_ids": identifiers, "log_sha256": files.digest(log)}
    files.write_json(log.with_suffix(".json"), receipt)

    if process.returncode:
        raise ValueError("Original Exomiser failed; see " + str(log))

    return receipt


def _progress(directory, identifiers, reporter, snapshot="2406"):
    try:
        completed = min(len(list(directory.glob("*-exomiser.scores.json"))), len(identifiers))

    except OSError:
        return

    reporter.update("measurements", stage="original CLI patients", snapshot=snapshot, completed=completed,
                    total=len(identifiers), patient=identifiers[min(completed, len(identifiers) - 1)])
