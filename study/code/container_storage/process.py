"""Run scientific launchers, monitor storage and forward cancellation to workers."""

import os
import signal
import subprocess
import sys

from . import terminal


CHECK_INTERVAL = 5


def execute(system, arguments, *, original=False, check=None):
    command = [sys.executable, "-B"]

    if original:
        command += ["-m", "original_benchmarks." + system]

    elif system == "prepare":
        command += ["-m", "common.data"]

    else:
        command += ["/app/run_" + system + ".py"]

    command += arguments

    if check is not None:
        check()

    with terminal.quiet_input():
        return _run(command, check)


def _run(command, check):
    options = {"user": 1000, "group": 1000, "extra_groups": []} if os.geteuid() == 0 else {}
    process = subprocess.Popen(command, start_new_session=True, **options)
    previous = {}

    def forward(number, frame):
        if process.poll() is None:
            try:
                os.killpg(process.pid, number)

            except ProcessLookupError:
                pass

    for number in (signal.SIGINT, signal.SIGTERM):
        previous[number] = signal.signal(number, forward)

    try:
        while True:
            try:
                return process.wait(timeout=CHECK_INTERVAL if check is not None else None)

            except subprocess.TimeoutExpired:
                check()

    except BaseException:
        # Stop the whole worker group before the coordinator exports its results.
        forward(signal.SIGINT, None)

        try:
            process.wait(timeout=60)

        except subprocess.TimeoutExpired:
            forward(signal.SIGKILL, None)
            process.wait()

        raise

    finally:
        for number, handler in previous.items():
            signal.signal(number, handler)
