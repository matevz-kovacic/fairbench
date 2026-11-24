"""Owned scratch directories and cancellable native processes."""

import subprocess
import tempfile
import time
from concurrent.futures import CancelledError
from contextlib import contextmanager
from pathlib import Path

from common import files


@contextmanager
def workspace(parent, prefix):
    parent = Path(parent).resolve()
    parent.mkdir(parents=True, exist_ok=True)
    directory = Path(tempfile.mkdtemp(prefix=prefix, dir=parent))
    failure = None

    try:
        yield directory

    except BaseException as error:
        failure = error
        raise

    finally:
        try:
            files.remove_tree(directory, root=parent)

        except Exception as error:
            if failure is None:
                raise

            failure.add_note("Could not release LIRICAL workspace: " + str(error))


def execute(arguments, log, *, timeout, cancel=None):
    """Close the child before callers delete any resources it may still hold."""
    if cancel is not None and cancel.is_set():
        raise CancelledError("LIRICAL patient execution cancelled")

    with Path(log).open("w", encoding="utf-8") as output:
        process = subprocess.Popen([str(value) for value in arguments], stdout=output, stderr=subprocess.STDOUT)

        try:
            code = _wait(process, timeout, cancel)

        except BaseException:
            process.terminate()

            try:
                process.wait(timeout=10)

            except subprocess.TimeoutExpired:
                process.kill()
                process.wait()

            raise

    text = Path(log).read_text(encoding="utf-8", errors="replace")

    if code or " ERROR " in text or "Exception in thread" in text:
        raise RuntimeError("LIRICAL process failed (exit " + str(code) + "): " + text[-6000:])

    return text


def _wait(process, timeout, cancel):
    if cancel is None:
        return process.wait(timeout=timeout)

    deadline = time.monotonic() + timeout

    while True:
        if cancel.is_set():
            raise CancelledError("LIRICAL patient execution cancelled")

        remaining = deadline - time.monotonic()

        if remaining <= 0:
            raise subprocess.TimeoutExpired(process.args, timeout)

        try:
            return process.wait(timeout=min(.25, remaining))

        except subprocess.TimeoutExpired:
            pass
