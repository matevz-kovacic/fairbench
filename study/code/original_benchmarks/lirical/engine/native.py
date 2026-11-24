"""
Unit: original_benchmarks.lirical.engine.native
Layer: Adapter
Purpose: Run a batch through the fixed native executable and expose its results.
Contract: Own process lifetime, query files and logs. Stop and release the child
          on every exceptional exit; progress reads never invalidate a run.
"""

import json
import os
import subprocess
import time

from common import files

from .. import acquisition


def evaluate(engine, snapshot, queries, reporter, label, *, inspect=False):
    with acquisition.workspace(snapshot.directory, "native-") as work:
        inputs = work / "patients.tsv"
        inputs.write_text("\n".join("\t".join((row["patient_id"], ",".join(row["terms"]), ",".join(row["negative_terms"]), row["target"]))
                                   for row in queries) + "\n", encoding="utf-8")
        arguments = ["java", "-Xmx3g", "-XX:ActiveProcessorCount=2", "-cp", os.pathsep.join((engine["classes"], engine["jar"])),
                     "OriginalLirical", str(snapshot.directory / "hp.obo"), str(snapshot.directory / "phenotype.hpoa"),
                     str(inputs), str(work / "results.jsonl"), str(work / "audit.json"), str(work / "progress.txt"), str(inspect).lower()]
        _run(arguments, work, queries, reporter, label)
        audit = files.read_json(work / "audit.json")

        with (work / "results.jsonl").open(encoding="utf-8") as stream:
            for line in stream:
                yield json.loads(line), audit


def _run(arguments, work, queries, reporter, label):
    deadline = time.monotonic() + 14400
    previous = None

    with (work / "native.log").open("w", encoding="utf-8") as log:
        process = subprocess.Popen(arguments, cwd=work, stdout=log, stderr=subprocess.STDOUT)

        try:
            while process.poll() is None:
                if time.monotonic() >= deadline:
                    raise TimeoutError("Native LIRICAL state exceeded four hours")

                previous = _progress(work / "progress.txt", previous, queries, reporter, label)

                try:
                    process.wait(timeout=1)

                except subprocess.TimeoutExpired:
                    continue

        finally:
            if process.poll() is None:
                process.kill()

            process.wait()

    if process.returncode:
        detail = (work / "native.log").read_text(encoding="utf-8", errors="replace")[-12000:]
        raise ValueError("Native LIRICAL failed (" + str(process.returncode) + "): " + detail)


def _progress(path, previous, queries, reporter, label):
    try:
        current = int(path.read_text())

    except (OSError, ValueError):
        return previous

    if current != previous and 1 <= current <= len(queries):
        reporter.update("measurements", stage="patients", snapshot=label, patient=queries[current - 1]["patient_id"],
                        completed=current, total=len(queries))

    return current
