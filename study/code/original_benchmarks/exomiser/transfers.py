"""
Unit: original_benchmarks.exomiser.transfers
Layer: Adapter
Purpose: Acquire large pinned archives through bounded resumable HTTP ranges.
Contract: Validate every range and the assembled SHA256/MD5 before atomic
          publication. Reuse common verification receipts; delete rejected data.
"""

from concurrent.futures import CancelledError, FIRST_COMPLETED, ThreadPoolExecutor, wait
from datetime import datetime, timezone
import hashlib
from pathlib import Path
from queue import Empty, SimpleQueue
from threading import Event
import urllib.error
import urllib.request
from urllib.parse import urlsplit

from common import files, http, verification, download_limits

from . import network


BLOCK_BYTES = 32 * 2**20
REQUEST_BYTES = 4 * 2**20
MIN_REQUEST_BYTES = 256 * 2**10
WORKERS = 4
OUTAGE_SECONDS = 6 * 60 * 60


def obtain(specification, destination, reporter=None):
    # The retained MD5-capable transfer implementation keeps its exact byte
    # checks. Join the same global admission pool as all SHA-pinned downloads.
    request = {"url": specification["url"], "destination": Path(destination),
               "expected_bytes": specification["bytes"]}
    with download_limits.guard(request):
        return _obtain(specification, destination, reporter)


def _obtain(specification, destination, reporter=None):
    if not specification.get("sha256") and not specification.get("md5"):
        raise ValueError("A complete-entity checksum is required for parallel acquisition")

    destination = Path(destination).resolve()
    parts = destination.with_name(destination.name + ".parts")

    if destination.exists():
        path = http.download_file(specification["url"], destination, expected_sha256=specification["sha256"],
                                  expected_md5=specification.get("md5"), expected_bytes=specification["bytes"])
        files.remove_tree(parts, root=destination.parent)

        return path

    # Phase 1: Bind resumable chunks to the exact pinned artifact and byte layout.
    parts.mkdir(parents=True, exist_ok=True)
    identity = {key: specification[key] for key in ("url", "sha256", "bytes")}
    identity["md5"] = specification.get("md5")
    identity["block_bytes"] = BLOCK_BYTES
    marker = parts / "identity.json"

    if marker.exists() and files.read_json(marker) != identity:
        raise ValueError("Partial download belongs to another pinned artifact")

    files.write_json(marker, identity)
    files.require_space(destination, 2 * specification["bytes"])
    count = (specification["bytes"] + BLOCK_BYTES - 1) // BLOCK_BYTES

    # Phase 2: Complete bounded ranges, retaining only verified chunks on interruption.
    _download(specification, destination, parts, count, reporter)

    # Phase 3: Check the complete entity before publishing any reusable final file.
    try:
        with files.atomic_file(destination) as temporary:
            sha256, md5 = _assemble(parts, count, temporary)

            if (temporary.stat().st_size != specification["bytes"]
                    or specification.get("sha256") and sha256 != specification["sha256"]
                    or specification.get("md5") and md5 != specification["md5"]):
                raise ValueError("Assembled archive differs from its published checksum or size")

            receipt = {"schema": 1, "page": False, "source_url": specification["url"], "sha256": sha256, "md5": md5,
                       "bytes": specification["bytes"], "acquisition": "verified_http_ranges",
                       "retrieved_utc": datetime.now(timezone.utc).isoformat(), "ranges": count,
                       "transfer_urls": sorted({url for index in range(count)
                                                for url in _sources(parts / (f"{index:05d}.json"), specification["url"])})}
            files.write_json(destination.with_name(destination.name + ".download.json"), receipt)

        verification.record(destination, sha256, md5=md5)

    except ValueError as error:
        files.delete_files([destination.with_name(destination.name + ".download.json")], failure=error)
        files.remove_tree(parts, root=destination.parent)
        raise

    files.remove_tree(parts, root=destination.parent)

    return destination


def _download(specification, destination, directory, count, reporter):
    stop, events = Event(), SimpleQueue()
    completed = 0
    _progress(reporter, destination.name, completed, count, events, changed=True)

    workers = download_limits.range_policy()["workers"] if download_limits.enabled() else WORKERS
    with ThreadPoolExecutor(max_workers=workers) as pool:
        pending = {pool.submit(_part, specification, directory, index, stop, events) for index in range(count)}

        try:
            while pending:
                finished, pending = wait(pending, timeout=1, return_when=FIRST_COMPLETED)

                for task in finished:
                    task.result()
                    completed += 1

                _progress(reporter, destination.name, completed, count, events, changed=bool(finished))

        finally:
            stop.set()

            for task in pending:
                task.cancel()


def _progress(reporter, name, completed, count, events, *, changed):
    message = None

    while True:
        try:
            message = events.get_nowait()

        except Empty:
            break

    if reporter and (changed or message):
        stage = "download " + name

        if message:
            stage += " | " + message

        reporter.update("initialization", stage=stage, completed=completed, total=count)


def _part(specification, directory, index, stop, events):
    start = index * BLOCK_BYTES
    size = min(BLOCK_BYTES, specification["bytes"] - start)
    destination = directory / (f"{index:05d}.part")
    receipt = destination.with_suffix(".json")

    if stop.is_set():
        raise CancelledError()

    if destination.exists() and receipt.exists():
        saved = files.read_json(receipt)

        if saved["bytes"] == size:
            try:
                verification.cached(destination, saved["sha256"], size)

                return

            except ValueError:
                pass

    # Invalid completed parts must not survive a failed replacement transfer.
    files.delete_files([destination, receipt, destination.with_name(destination.name + ".verified.json")])

    # Keep the cache layout unchanged, but fill each part with bounded requests.
    # A connection failure retains the accepted prefix for the next byte range.
    with files.atomic_file(destination) as temporary:
        urls = _fill(specification, start, size, temporary, stop, events, index)
        checksum = files.digest(temporary)

    files.write_json(receipt, {"bytes": size, "sha256": checksum, "transfer_url": urls[-1], "transfer_urls": urls})
    verification.record(destination, checksum)


def _fill(specification, start, size, temporary, stop, events, index):
    temporary.write_bytes(b"")
    recovery = network.Recovery(seconds=OUTAGE_SECONDS)
    urls = network.urls(specification["url"])
    used = []
    attempt = 0
    request_bytes = REQUEST_BYTES
    interrupted = None

    while not stop.is_set():
        received = temporary.stat().st_size

        if received == size:
            return used

        url = urls[attempt % len(urls)]

        if attempt:
            events.put("retrying via " + urlsplit(url).hostname)

        try:
            _receive({**specification, "url": url}, start + received, min(request_bytes, size - received),
                     temporary, stop=stop, append=True, progress=recovery.progress)
            events.put(f"chunk {index + 1}: {temporary.stat().st_size / 2**20:.1f}/{size / 2**20:.1f} MiB")

        except Exception as error:
            if (url != specification["url"] and isinstance(error, urllib.error.HTTPError)
                    and error.code in (403, 404) and interrupted is not None):
                # An unavailable optional alias must not turn a temporary failure
                # at the canonical source into a permanent archive failure.
                urls.remove(url)
                error = interrupted

            if network.retryable(error):
                interrupted = error
                request_bytes = max(MIN_REQUEST_BYTES, request_bytes // 2)

            delay = recovery.delay(error)
            attempt += 1
            held = temporary.stat().st_size
            events.put(network.reason(error) + f"; kept {held / 2**20:.1f}/{size / 2**20:.1f} MiB"
                       + "; retry in " + str(round(delay)) + "s")
            stop.wait(delay)

        finally:
            if temporary.stat().st_size > received and url not in used:
                used.append(url)

    raise CancelledError()


def _receive(specification, start, size, destination, *, stop=None, append=False, progress=None):
    end = start + size - 1
    request = urllib.request.Request(specification["url"], headers={"Range": f"bytes={start}-{end}", "Accept-Encoding": "identity"})
    expected = {f"bytes {start}-{end}/{specification['bytes']}", f"bytes {start}-{end}/*"}
    checksum = hashlib.sha256()
    received = 0

    with urllib.request.urlopen(request, timeout=network.SOCKET_TIMEOUT) as response:
        if response.status != 206 or response.headers.get("Content-Range") not in expected:
            raise ValueError("Server did not return the exact requested byte range")

        if response.headers.get("Content-Encoding", "identity").lower() != "identity":
            raise ValueError("Server transformed the requested archive bytes")

        with destination.open("ab" if append else "wb") as output:
            while block := response.read(min(64 * 2**10, size - received + 1)):
                if stop is not None and stop.is_set():
                    raise CancelledError()

                received += len(block)

                if received > size:
                    raise ValueError("Server returned more bytes than the requested range")

                checksum.update(block)
                output.write(block)

                if progress is not None:
                    progress()

    if received != size:
        raise ConnectionError("Incomplete HTTP range")

    return checksum.hexdigest()


def _assemble(directory, count, destination):
    sha256, md5 = hashlib.sha256(), hashlib.md5()

    with destination.open("wb") as output:
        for index in range(count):
            with (directory / (f"{index:05d}.part")).open("rb") as source:
                while block := source.read(4 * 2**20):
                    sha256.update(block)
                    md5.update(block)
                    output.write(block)

    return sha256.hexdigest(), md5.hexdigest()


def _sources(receipt, original):
    saved = files.read_json(receipt)

    return saved.get("transfer_urls") or [saved.get("transfer_url", original)]
