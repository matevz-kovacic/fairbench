"""Linux download admission shared by all reconstruction containers.

Locks are released by the kernel after a crash. Receipts are never used as lock
ownership. Reservations cover both range parts and the assembled file; they are
conservative because already-written bytes also reduce filesystem free space.
Unknown lengths get an exclusive remaining-space budget. HTTP length metadata
only sizes a reservation: the caller's checksum remains the identity check.

This bounds DOWNLOAD storage. Dataset extraction and native scoring still need
their own scratch space; the free-space reserve must cover those operations.
"""
from contextlib import contextmanager
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import threading
import time
from urllib.parse import urlsplit

_LOCAL = threading.local()


def _integer(name, default, minimum=1, maximum=None):
    result = int(os.environ.get(name, str(default)))
    if result < minimum or maximum is not None and result > maximum:
        raise ValueError("Invalid download setting: " + name)
    return result


def range_policy():
    return {"workers": _integer("FAIRBENCH_DOWNLOAD_RANGES", 4, maximum=16),
            "minimum_bytes": 16 * 2**20, "part_bytes": 8 * 2**20,
            "timeout_seconds": 300, "connect_timeout_seconds": 30,
            "attempts": 3, "retry_delay_seconds": 2, "copy_buffer_bytes": 4 * 2**20}


def enabled():
    return os.environ.get("FAIRBENCH_PARALLEL_DOWNLOADS") == "1"


def _lock(path, *, blocking=True):
    stream = path.open("a+b")
    try:
        fcntl.flock(stream, fcntl.LOCK_EX | (0 if blocking else fcntl.LOCK_NB))
        return stream
    except BlockingIOError:
        stream.close()
        return None


def _record(stream, value):
    stream.seek(0)
    stream.truncate()
    stream.write(json.dumps(value).encode())
    stream.flush()


def _length(request):
    if request.get("expected_bytes") is not None:
        return request["expected_bytes"]
    protocols = "=https" if request["url"].startswith("https:") else "=http,https"
    command = ["curl", "--disable", "--silent", "--fail", "--location", "--head",
               "--max-redirs", "10", "--proto", "=http,https", "--proto-redir", protocols,
               "--connect-timeout", "10", "--max-time", "30",
               "--header", "Accept-Encoding: identity", request["url"]]
    result = subprocess.run(command, capture_output=True, timeout=35)
    if result.returncode:
        return None
    # Only the final response's length applies after redirects.
    blocks = re.split(rb"\r?\n\r?\n", result.stdout.strip())
    matches = re.findall(rb"(?im)^content-length:\s*(\d+)\s*$", blocks[-1])
    return int(matches[-1]) if matches else None


def _admit(control, request, length, reserve, maximum, per_host):
    host = urlsplit(request["url"]).hostname
    directory = request["destination"].parent
    device = directory.stat().st_dev
    with _lock(control / "registry.lock"):
        occupied = []
        free_slot = None
        # Scan every slot, even after a configuration lowers the limit. This
        # prevents older, still-running workers disappearing from accounting.
        for path in sorted(control.glob("slot-*.lock")):
            handle = _lock(path, blocking=False)
            if handle is None:
                value = json.loads(path.read_bytes())
                occupied.append(value)
            else:
                handle.close()
        if len(occupied) >= maximum or sum(row["host"] == host for row in occupied) >= per_host:
            return None
        free = shutil.disk_usage(directory).free - reserve
        committed = sum(row["reserved"] for row in occupied if row["device"] == device)
        if length is None and committed:
            return None
        budget = max(1, 2 * length) if length is not None else free
        if budget > free - committed or budget <= 0:
            if committed:
                return None
            raise ValueError("Insufficient download space above the configured reserve")
        for index in range(maximum):
            free_slot = _lock(control / ("slot-" + str(index) + ".lock"), blocking=False)
            if free_slot is not None:
                break
        if free_slot is None:
            return None
        _record(free_slot, {"host": host, "device": device, "reserved": budget})
        return free_slot, max(1, length if length is not None else budget // 2)


@contextmanager
def guard(request):
    if not enabled():
        yield request
        return
    control = Path(os.environ.get("FAIRBENCH_DOWNLOAD_CONTROL", "/tmp/fairbench-download-control"))
    control.mkdir(parents=True, exist_ok=True)
    target = request["destination"].resolve()
    active = getattr(_LOCAL, "active", {})
    if target in active:
        # The original Exomiser transfer owner verifies cached files through
        # common.http. A nested check in this SAME thread already owns admission.
        yield request | active[target]
        return
    target.parent.mkdir(parents=True, exist_ok=True)
    key = hashlib.sha256(str(target).encode()).hexdigest()
    # Same destination in one container/process must never have two writers.
    # Native data trees are separate across systems; shared acquisition has its
    # own generation lock, and all stages share the admission directory.
    with _lock(control / ("destination-" + key + ".lock")):
        if target.exists():
            _LOCAL.active = active | {target: {}}
            try:
                yield request
            finally:
                _LOCAL.active = active
            return
        length = _length(request)
        maximum = _integer("FAIRBENCH_DOWNLOAD_FILES", 4, maximum=32)
        per_host = _integer("FAIRBENCH_DOWNLOADS_PER_HOST", 2, maximum=32)
        reserve = _integer("FAIRBENCH_DOWNLOAD_RESERVE_BYTES", 20 * 2**30, minimum=0)
        deadline = time.monotonic() + _integer("FAIRBENCH_DOWNLOAD_WAIT_SECONDS", 7200)
        while True:
            admitted = _admit(control, request, length, reserve, maximum, per_host)
            if admitted is not None:
                break
            if time.monotonic() >= deadline:
                raise TimeoutError("Download admission timed out waiting for network/disk capacity")
            time.sleep(0.1)
        slot, ceiling = admitted
        try:
            _LOCAL.active = active | {target: {"transfer_max_bytes": ceiling}}
            yield request | _LOCAL.active[target]
        finally:
            _LOCAL.active = active
            # Registry prevents readers observing a half-written slot record.
            with _lock(control / "registry.lock"):
                _record(slot, {})
                slot.close()
