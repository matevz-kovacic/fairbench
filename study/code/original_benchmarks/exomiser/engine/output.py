"""
Unit: original_benchmarks.exomiser.engine.output
Layer: Adapter
Purpose: Capture sequential native outputs through pipes without raw disk files.
Contract: Own and reap the collector; remove pipes and projections on every exit.
          The original Java writer and diagnostic algorithm remain unchanged.
"""

from contextlib import contextmanager
import os
from pathlib import Path
import subprocess
import sys

from common import files


def paths(directory, count):
    return [Path(directory) / (str(index) + "-exomiser.scores.json") for index in range(count)]


@contextmanager
def capture(directory, count, log):
    if not hasattr(os, "mkfifo"):
        raise ValueError("Native output streaming requires POSIX pipes; run the Exomiser Docker image")

    directory = Path(directory)
    pipes = [directory / (str(index) + "-exomiser.json") for index in range(count)]
    projected = paths(directory, count)
    temporaries = [path.with_name(path.name + ".tmp") for path in projected]

    if any(path.exists() for path in [*pipes, *projected, *temporaries]):
        raise ValueError("Native output capture requires unused output paths")

    process = None
    failure = None
    log.parent.mkdir(parents=True, exist_ok=True)

    try:
        # Review note: Bound storage without truncating native output
        # The unmodified Java writer sees a normal pathname backed by a FIFO.
        # The collector must drain each whole JSON document and finish successfully;
        # an early pipe close must be treated as failure, not as a short candidate list.
        for path in pipes:
            os.mkfifo(path)

        with log.open("wb") as diagnostics:
            process = subprocess.Popen([sys.executable, "-B", "-m", __name__, str(directory), str(count)],
                                       stdout=diagnostics, stderr=subprocess.STDOUT)
            yield process

    except BaseException as error:
        failure = error
        raise

    finally:
        if process is not None:
            if process.poll() is None:
                process.kill()

            process.wait()

        files.delete_files([*pipes, *projected, *temporaries], failure=failure)


def finish(process, log):
    try:
        code = process.wait(timeout=30)

    except subprocess.TimeoutExpired as error:
        raise ValueError("Original CLI did not finish every native output; see " + str(log)) from error

    if code:
        raise ValueError("Native output capture failed; see " + str(log))


def collect(directory, count):
    from .projection import project

    for index, destination in enumerate(paths(directory, count)):
        pipe = Path(directory) / (str(index) + "-exomiser.json")

        with pipe.open("rb") as source:
            project(source, destination)

        files.delete_file(pipe)


if __name__ == "__main__":
    collect(Path(sys.argv[1]), int(sys.argv[2]))
