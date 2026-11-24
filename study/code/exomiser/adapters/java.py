"""
Unit: exomiser.adapters.java
Layer: Adapter
Purpose: Compile and execute isolated Java workers with durable process logs.
Contract: Argument arrays only; no shell. Bound heap and runtime, monitor disk
          reserve, propagate both pipe exits, terminate children before cleanup.
          Classpath isolates historical and selected readers. No other adapters.
"""

import hashlib
import json
import os
import shutil
import subprocess
import time
from concurrent.futures import CancelledError, ThreadPoolExecutor
from pathlib import Path


SOURCE = Path(__file__).parents[1] / "dataset_normalization" / "java"
DEPENDENCIES = {
    "DecodeLegacyAlleles": ("AllelePropertyDigest",),
    "DecodePinnedAlleles": ("AllelePropertyDigest",),
}


def runtime_identity(runtime):
    executable = shutil.which("java")
    compiler = shutil.which("javac")

    if executable is None or compiler is None:
        raise ValueError("A Java 21 JDK (java and javac) is required")

    result = subprocess.run([executable, "-version"], capture_output=True, check=True, text=True)

    dependencies = {}

    for reader in ("pinned", "legacy", "h2_legacy", "jannovar_0.23", "jannovar_0.24"):
        path = runtime[reader]
        paths = sorted(path.glob("*.jar")) if path.is_dir() else [path]
        dependencies[reader] = {held.name: _hash(held) for held in paths}

    return {"java": executable, "javac": compiler, "version": (result.stderr + result.stdout).strip(),
            "engine_sha256": _hash(runtime["jar"]), "dependencies": dependencies}


def classpath(engine, reader):
    runtime = engine["runtime"]

    if reader == "pinned_h2_legacy":
        libraries = [runtime["h2_legacy"], *sorted(path for path in runtime["pinned"].glob("*.jar")
                                                if not path.name.startswith("h2-"))]
        return os.pathsep.join(map(str, libraries))

    if reader == "h2_legacy":
        return str(runtime[reader])

    if reader.startswith("jannovar_"):
        return os.pathsep.join((str(runtime[reader]), str(runtime["pinned"] / "*")))

    return str(runtime[reader] / "*")


def command(engine, reader, worker, arguments, workspace):
    cp = classpath(engine, reader)
    source = SOURCE / (worker + ".java")
    sources = [source, *(SOURCE / (name + ".java") for name in DEPENDENCIES.get(worker, ()))]
    identities = {path.name: _hash(path) for path in sources}
    identity = hashlib.sha256((cp + json.dumps(identities, sort_keys=True)).encode()).hexdigest()[:20]
    classes = workspace["work"] / "classes" / identity

    if not (classes / (worker + ".class")).exists():
        classes.mkdir(parents=True, exist_ok=True)
        execute([engine["runtime"]["identity"]["javac"], "-nowarn", "-cp", cp,
                 "-d", str(classes), *map(str, sources)], workspace, "compile-" + worker + "-" + reader)

        (workspace["reports"] / ("compile-" + worker + "-" + reader + ".identity.json")).write_text(
            json.dumps({"source_sha256": identities[source.name], "sources": identities,
                        "class_sha256": _hash(classes / (worker + ".class")),
                        "reader": reader, "classpath": cp}, indent=2) + "\n", encoding="utf-8")

    return [engine["runtime"]["identity"]["java"], "-Xmx4g", "-cp", os.pathsep.join((str(classes), cp)),
            worker, *map(str, arguments)]


def run(engine, reader, worker, arguments, workspace, label):
    return execute(command(engine, reader, worker, arguments, workspace), workspace, label)


def execute(arguments, workspace, label, cwd=None):
    cancel = workspace.get("cancel")
    _check_cancel(cancel)
    log = workspace["reports"] / (label + ".log")
    record = workspace["reports"] / (label + ".command.json")
    started = time.monotonic()

    with log.open("wb") as output:
        process = subprocess.Popen(list(map(str, arguments)), cwd=cwd, stdout=output, stderr=subprocess.STDOUT)

        try:
            _wait([process], workspace["work"], check=lambda: _check_cancel(cancel))

        finally:
            _stop([process])
            record.write_text(json.dumps({"arguments": list(map(str, arguments)), "exit": process.returncode,
                                          "seconds": time.monotonic() - started}, indent=2) + "\n", encoding="utf-8")

    if process.returncode != 0:
        raise ValueError({"code": "native_process_failed", "message": "Native process failed; see its retained log.",
                          "context": {"log": str(log), "exit": process.returncode}})

    return {"log": str(log), "seconds": time.monotonic() - started, "exit": process.returncode}


def _check_cancel(cancel):
    if cancel is not None and cancel.is_set():
        raise CancelledError("Native Exomiser execution cancelled")


def pipe(left, right, workspace, label):
    processes = []
    started = time.monotonic()
    reader_path = workspace["reports"] / (label + "-reader.log")
    writer_path = workspace["reports"] / (label + "-writer.log")

    with reader_path.open("wb") as reader_log, writer_path.open("wb") as writer_log:
        try:
            source = subprocess.Popen(left, stdout=subprocess.PIPE, stderr=reader_log)
            processes.append(source)
            target = subprocess.Popen(right, stdin=source.stdout, stdout=writer_log, stderr=subprocess.STDOUT)
            processes.append(target)
            source.stdout.close()
            _wait(processes, workspace["work"])

        finally:
            _stop(processes)
            (workspace["reports"] / (label + ".command.json")).write_text(json.dumps({
                "reader": left, "writer": right, "exit_codes": [process.returncode for process in processes],
                "seconds": time.monotonic() - started,
            }, indent=2) + "\n", encoding="utf-8")

    exits = [process.returncode for process in processes]

    if exits != [0, 0]:
        raise ValueError({"code": "native_pipe_failed", "message": "Native conversion failed; see the reader and writer diagnostics.",
                          "context": {"exit_codes": exits, "label": label,
                                      "reader_log": str(reader_path), "writer_log": str(writer_path),
                                      "reader_detail": _log_tail(reader_path), "writer_detail": _log_tail(writer_path)}})


def _log_tail(path):
    try:
        with path.open("rb") as stream:
            stream.seek(max(0, path.stat().st_size - 4096))

            return stream.read(4096).decode("utf-8", errors="replace").strip()

    except OSError:
        return "Diagnostic log unavailable"


def consume_output(arguments, workspace, label, consumer):
    """Consume binary stdout with bounded memory; retain stderr and monitor the child.

    Consumer errors stop the writer before its pipe can block. Worker errors and
    resource limits also fail the inspection, even if a partial stream was readable.
    """
    log = workspace["reports"] / (label + ".log")
    started = time.monotonic()
    with log.open("wb") as errors, ThreadPoolExecutor(max_workers=1) as pool:
        process = subprocess.Popen(list(map(str, arguments)), stdout=subprocess.PIPE, stderr=errors)
        try:
            reading = pool.submit(consumer, process.stdout)
            _wait([process], workspace["work"], check=lambda: _check_reader(reading))
            if process.returncode != 0:
                raise ValueError({"code": "native_process_failed", "context": {"log": str(log), "exit": process.returncode}})
            return reading.result()
        finally:
            _stop([process])
            process.stdout.close()
            (workspace["reports"] / (label + ".command.json")).write_text(json.dumps({
                "arguments": list(map(str, arguments)), "exit": process.returncode,
                "seconds": time.monotonic() - started, "stdout": "consumed_as_stream",
            }, indent=2) + "\n", encoding="utf-8")


def _check_reader(reading):
    if reading.done():
        reading.result()


def _wait(processes, directory, check=None):
    deadline = time.monotonic() + 24 * 3600

    while any(process.poll() is None for process in processes):
        if check is not None:
            check()
        if any(process.poll() not in (None, 0) for process in processes):
            return

        if time.monotonic() > deadline or shutil.disk_usage(directory).free < 5 * 2**30:
            raise ValueError({"code": "native_resource_limit", "message": "Native job reached its time or disk limit."})

        time.sleep(1)


def _stop(processes):
    for process in processes:
        if process.poll() is None:
            process.terminate()

    for process in processes:
        try:
            process.wait(timeout=10)

        except subprocess.TimeoutExpired:
            process.kill()
            process.wait()


def _hash(path):
    with Path(path).open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()
