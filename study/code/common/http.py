"""
Unit: common.http
Layer: Adapter
Purpose: Save HTTP resources through curl with retries and verified publication.
Contract: download_file() and fetch_page() return a pathlib.Path. Destinations
          are caller-supplied; no machine-specific paths or shell commands.
          One writer per destination is required. This adapter owns adjacent
          .tmp, .tmp.json, .headers.tmp and .download.json[.tmp] files. Local
          verification state is kept separately in .verified.json[.tmp] files.
          Resume requires a caller-supplied SHA-256; otherwise restart safely.
          Check SHA-256, optional MD5 and expected size before publication.
          Reuse an unchanged file's verification stamp;
          rehash changed files and receipts created before stamps were introduced.
          Verified local imports may supply a receipt explicitly marked as a
          local copy; they need no HTTP transfer to become reusable downloads.
          Pages are complete snapshots, limited to 10 MiB, never partial resumes.
          Save URL, response headers, retrieval time, size and hash in a receipt
          before atomically renaming the payload. Retain receipts and snapshots
          for replay: a fixed study date cannot freeze a changing website.
          curl verifies TLS, follows bounded HTTP(S) redirects, and retries
          transient failures. Interrupted pinned files can resume on a later call.
          Progress is optional: its filesystem reads and observer I/O failures
          cannot abort a transfer. Payload and receipt I/O remain mandatory.
          Raise ValueError({code, message, context}) for boundary failures.
"""

import hashlib
import json
import re
import shutil
import subprocess
import time
from contextlib import contextmanager
from contextvars import ContextVar
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlsplit

from . import files, verification, ranges, download_limits


_PAGE_LIMIT = 10 * 1024 * 1024
_FILE_TIMEOUT = 6 * 60 * 60
_PAGE_TIMEOUT = 60
_RETRIES = 4
_STALL_TIMEOUT = 60
_RETRY_DELAY = 1
_TRANSIENT_EXITS = {5, 6, 7, 18, 28, 52, 55, 56, 92}
_TRANSIENT_STATUSES = {408, 429, 500, 502, 503, 504}
_OBSERVER = ContextVar("http_transfer_observer", default=None)
_METADATA_MARKER = b"\nFAIRBENCH_HTTP_METADATA:"


@contextmanager
def observe_transfers(callback):
    """Report transfers to the current coordinator without coupling HTTP to its UI."""
    token = _OBSERVER.set(callback)

    try:
        yield

    finally:
        _OBSERVER.reset(token)


def download_file(url, destination, *, expected_sha256=None, expected_md5=None, expected_bytes=None, resume=True, parallel=None):
    # Phase 1: Validate the external request.
    request = _validate_request(url, destination, expected_sha256, resume, False,
                                expected_md5=expected_md5, expected_bytes=expected_bytes)

    if parallel is None and download_limits.enabled():
        parallel = download_limits.range_policy()
    if parallel is not None:
        request["parallel"] = ranges.validate(parallel)

    # Phase 2: Reuse or acquire and publish the verified file.
    with download_limits.guard(request) as admitted:
        return _save(admitted)


def fetch_page(url, destination):
    # Phase 1: Validate the snapshot request.
    request = _validate_request(url, destination, None, False, True)

    # Phase 2: Save or replay the complete page snapshot and its evidence.
    return _save(request)


def _validate_request(url, destination, expected_sha256, resume, page, *, expected_md5=None, expected_bytes=None):
    if not isinstance(url, str) or re.search(r"[\s\x00-\x1f\x7f]", url):
        raise _error("http_invalid_url", "URL must be an HTTP(S) URL without whitespace.")

    try:
        address = urlsplit(url)
        port = address.port
    except ValueError as error:
        raise _error("http_invalid_url", "URL is malformed.") from error

    if address.scheme not in ("http", "https") or not address.hostname:
        raise _error("http_invalid_url", "Only HTTP and HTTPS URLs are supported.")
    if address.username is not None or address.password is not None:
        raise _error("http_invalid_url", "Credentials embedded in URLs are unsupported.")
    if address.fragment or port == 0:
        raise _error("http_invalid_url", "URL fragments and port zero are unsupported.")
    if not isinstance(destination, (str, Path)) or not str(destination).strip():
        raise _error("http_invalid_destination", "Destination must name a file.")
    if not isinstance(resume, bool):
        raise _error("http_invalid_resume", "resume must be a boolean.")
    if expected_sha256 is not None:
        expected_sha256 = _validate_digest(expected_sha256)

    if expected_md5 is not None:
        expected_md5 = _validate_digest(expected_md5, "MD5", 32)

    if expected_bytes is not None and (type(expected_bytes) is not int or expected_bytes < 0):
        raise _error("http_invalid_size", "Expected byte count must be a nonnegative integer.")

    destination = Path(destination)
    if not destination.name or "\x00" in str(destination):
        raise _error("http_invalid_destination", "Destination must name a file.")

    return {
        "url": url,
        "destination": destination,
        "expected_sha256": expected_sha256,
        "expected_md5": expected_md5,
        "expected_bytes": expected_bytes,
        "resume": resume and expected_sha256 is not None,
        "page": page,
    }


def _validate_digest(value, algorithm="SHA-256", length=64):
    if not isinstance(value, str) or re.fullmatch(r"[0-9a-fA-F]{" + str(length) + "}", value) is None:
        raise _error("http_invalid_checksum", "Expected " + algorithm + " must contain " + str(length) + " hexadecimal digits.")

    return value.lower()


def _save(request):
    # Phase 1: Contain filesystem and process boundary failures.
    try:
        return _obtain(request)
    except OSError as error:
        raise _error("http_io_failed", "Cannot access download files or start curl.", request) from error
    except subprocess.TimeoutExpired as error:
        raise _error("http_timeout", "The download exceeded its time budget.", request) from error


def _obtain(request):
    # Phase 1: Verify any completed artifact before consulting the network.
    destination = request["destination"]
    if destination.exists():
        return _reuse(request)

    # Phase 2: Prepare resumable state and perform the transfer.
    destination.parent.mkdir(parents=True, exist_ok=True)
    try:
        offset = _prepare_partial(request)
        response = _transfer(request, offset)

    except BaseException as error:
        _discard_unresumable(request, failure=error)
        raise

    # Phase 3: Verify the payload, record evidence, and publish it.
    try:
        _progress(request, "verifying")
        digest = _verify_payload(request)
        published = _publish(request, response, digest)

    except BaseException as error:
        _discard_download(request, failure=error)
        raise

    _progress(request, "complete")

    return published


def _reuse(request):
    destination = request["destination"]
    receipt = _read_json(_adjacent(request, ".download.json"))
    if receipt is None or receipt.get("schema") != 1:
        raise _error("http_receipt_invalid", "Existing file has no valid download receipt.", request)
    if receipt.get("source_url") != request["url"] or receipt.get("page") != request["page"]:
        raise _error("http_source_conflict", "Destination belongs to a different request.", request)

    digest = receipt.get("sha256")
    size = destination.stat().st_size
    if receipt.get("bytes") != size:
        raise _error("http_cached_file_changed", "Existing file does not match its receipt.", request)
    if request["expected_sha256"] is not None and request["expected_sha256"] != digest:
        raise _error("http_checksum_mismatch", "Existing file differs from the expected SHA-256.", request)
    if request["page"] and size > _PAGE_LIMIT:
        raise _error("http_page_too_large", "Saved page exceeds the size limit.", request)

    try:
        verification.cached(destination, digest, size)

    except ValueError as error:
        raise _error("http_cached_file_changed", "Existing file does not match its receipt.", request) from error

    _check_cached_constraints(request, digest, size)

    return destination


def _check_cached_constraints(request, digest, size):
    """Validate earlier downloads once against constraints absent from old receipts."""
    try:
        _check_size(request, size)

        if request.get("expected_md5") is not None:
            verification.cached(request["destination"], digest, size, expected_md5=request["expected_md5"])

    except ValueError as error:
        _discard_download(request, failure=error)
        raise


def _prepare_partial(request):
    partial = _adjacent(request, ".tmp")
    identity = {"url": request["url"], "sha256": request["expected_sha256"]}
    previous = _read_json(_adjacent(request, ".tmp.json"))
    if not request["resume"] or previous != identity:
        partial.unlink(missing_ok=True)

    _write_json(_adjacent(request, ".tmp.json"), identity)
    if not partial.exists():
        return 0

    return partial.stat().st_size


def _transfer(request, offset):

    # A pinned file can use independent range workers; publication still uses the
    # existing whole-file verification and receipt path below.
    policy = request.get("parallel")

    # Avoid range probes for files already known to be small. Besides reducing
    # requests, this avoids opening a redundant full response at servers that
    # ignore Range and only advertise Content-Length in their headers.
    known_size = request.get("expected_bytes", request.get("transfer_max_bytes"))
    if known_size is None:
        known_size = request.get("transfer_max_bytes")
    if policy and request["resume"] and (known_size is None or known_size - offset >= policy["minimum_bytes"]):
        response = ranges.transfer(request, offset, policy)

        if response is not None:
            return response

    # Phase 1: Bound the entire transfer, while allowing recovery after a late stall.
    attempt_budget = _PAGE_TIMEOUT if request["page"] else _FILE_TIMEOUT
    deadline = time.monotonic() + attempt_budget * (_RETRIES + 1)

    for attempt in range(_RETRIES + 1):
        remaining = max(1, deadline - time.monotonic())
        current = request | {"transfer_timeout": min(remaining, attempt_budget),
                             "attempt": attempt + 1}
        result, response = _invoke_curl(current, offset)

        # Phase 2: A server rejecting ranges gets one clean restart per attempt.
        if offset > 0 and (result.returncode in (33, 36) or response.get("http_code") == 416):
            _adjacent(request, ".tmp").unlink(missing_ok=True)
            offset = 0
            current["transfer_timeout"] = min(attempt_budget, max(1, deadline - time.monotonic()))
            result, response = _invoke_curl(current, offset)

        transient = (result.returncode in _TRANSIENT_EXITS
                     or response.get("http_code") in _TRANSIENT_STATUSES)

        if not transient or attempt == _RETRIES or time.monotonic() >= deadline:
            break

        # Phase 3: Resume from the bytes just received, not the original offset.
        _progress(current, "retrying")
        time.sleep(min(_RETRY_DELAY * 2**attempt, max(0, deadline - time.monotonic())))
        offset = _prepare_partial(request)

    # Phase 4: Retain pinned partials on exhaustion; never publish a failed transfer.
    _check_response(request, result, response, offset)

    return response


def _invoke_curl(request, offset):
    arguments = _curl_arguments(request, offset)
    transfer_timeout = request.get("transfer_timeout", _PAGE_TIMEOUT if request["page"] else _FILE_TIMEOUT)
    process_budget = transfer_timeout + 30
    result = _run_curl(arguments, request, offset, process_budget)
    try:
        response = json.loads(result.stdout)
    except (ValueError, UnicodeError):
        response = {}
    if not isinstance(response, dict):
        response = {}

    return result, response


def _run_curl(arguments, request, offset, budget):
    # Open without O_APPEND: appending through curl corrupts writes on Docker's
    # Windows bind mount. A positioned descriptor preserves the existing prefix.
    mode = "r+b" if offset else "wb"

    with _adjacent(request, ".tmp").open(mode, buffering=0) as destination:
        actual_offset = destination.seek(0, 2)

        if actual_offset != offset:
            raise _error("http_partial_changed", "Partial length changed before transfer.", request,
                         expected_bytes=offset, observed_bytes=actual_offset)

        return _receive(arguments, request, destination, offset, budget)


def _receive(arguments, request, destination, offset, budget):
    # The adapter owns the process, including termination before caller cleanup.
    process = subprocess.Popen(arguments, stdout=destination, stderr=subprocess.PIPE)
    deadline = time.monotonic() + budget
    previous_time, previous_bytes = time.monotonic(), offset

    try:
        while True:
            remaining = deadline - time.monotonic()

            if remaining <= 0:
                raise subprocess.TimeoutExpired(arguments, budget)

            try:
                _, stderr = process.communicate(timeout=min(1, remaining))
                diagnostics, marker, metadata = stderr.rpartition(_METADATA_MARKER)

                return subprocess.CompletedProcess(arguments, process.returncode,
                                                   metadata.strip() if marker else b"", diagnostics if marker else stderr)

            except subprocess.TimeoutExpired:
                if _OBSERVER.get() is None:
                    continue

                now = time.monotonic()

                try:
                    received = _partial_size(request)

                except OSError:
                    continue

                speed = max(0, received - previous_bytes) / max(0.001, now - previous_time)
                _progress(request, "downloading", speed=speed, received=received)
                previous_time, previous_bytes = now, received

    except BaseException as error:
        try:
            if process.poll() is None:
                process.kill()

            process.communicate()

        except Exception as cleanup_error:
            error.add_note("Could not reap curl: " + str(cleanup_error))

        raise


def _partial_size(request):
    partial = _adjacent(request, ".tmp")

    return partial.stat().st_size if partial.exists() else 0


def _progress(request, status, *, speed=0, received=None):
    observer = _OBSERVER.get()

    if observer is None:
        return

    try:
        if received is None:
            received = 0 if status == "complete" else _partial_size(request)

        total = request.get("expected_bytes") if status == "complete" else _progress_total(request)
        observer({"file": request["destination"].name, "status": status, "received_bytes": received,
                  "total_bytes": total, "bytes_per_second": speed, "attempt": request.get("attempt", 1)})

    except OSError:
        # Keep the last display when sampling or rendering fails. Interrupts and
        # programming errors still propagate; verification does not use this path.
        return


def _progress_total(request):
    expected = request.get("expected_bytes")

    if expected is not None:
        return expected

    try:
        content = _adjacent(request, ".headers.tmp").read_text(encoding="iso-8859-1")

    except OSError:
        # curl may still be writing this file. An unknown display total is safe;
        # _receipt reads the headers strictly after the transfer has finished.
        return None

    content = content.strip().split("\n\n")[-1]
    ranges = re.findall(r"(?im)^content-range:\s*bytes\s+\d+-\d+/(\d+|\*)", content)
    lengths = re.findall(r"(?im)^content-length:\s*(\d+)", content)

    if ranges and ranges[-1] != "*":
        return int(ranges[-1])

    if not ranges and lengths:
        return int(lengths[-1])

    return None


def _curl_arguments(request, offset):
    executable = shutil.which("curl")
    if executable is None:
        raise _error("http_curl_missing", "curl is required but was not found on PATH.", request)

    redirect_protocols = "=http,https"
    if urlsplit(request["url"]).scheme == "https":
        redirect_protocols = "=https"

    arguments = [
        executable, "--disable", "--silent", "--show-error", "--fail",
        "--location", "--max-redirs", "10", "--proto", "=http,https",
        "--proto-redir", redirect_protocols,
        "--connect-timeout", "30", "--speed-limit", "1", "--speed-time", str(_STALL_TIMEOUT),
        "--header", "Accept-Encoding: identity",
        "--output", "-",
        "--dump-header", str(_adjacent(request, ".headers.tmp")),
        "--write-out", "%{stderr}" + _METADATA_MARKER.decode() + "%{json}\n",
    ]
    timeout = request.get("transfer_timeout", _PAGE_TIMEOUT if request["page"] else _FILE_TIMEOUT)
    arguments.extend(["--max-time", str(timeout)])

    if request["page"]:
        arguments.extend(["--max-filesize", str(_PAGE_LIMIT)])
    elif "transfer_max_bytes" in request:
        arguments.extend(["--max-filesize", str(request["transfer_max_bytes"])])
    else:
        available = shutil.disk_usage(request["destination"].parent).free - 5 * 2**30
        if available <= 0:
            raise _error("http_storage_reserve", "Download would cross the 5 GiB disk reserve.", request)
        arguments.extend(["--max-filesize", str(available + offset)])

    if offset > 0:
        arguments.extend(["--continue-at", str(offset)])

    arguments.extend(["--url", request["url"]])
    return arguments


def _check_response(request, result, response, offset):
    status = response.get("http_code")
    if result.returncode != 0:
        detail = result.stderr.decode("utf-8", errors="replace").strip()[:1000]
        raise _error(
            "http_transfer_failed", "curl could not complete the download.", request,
            curl_exit=result.returncode, http_status=status, detail=detail,
        )

    expected_status = 200
    if offset > 0:
        expected_status = 206
    if status != expected_status:
        error = _error("http_unexpected_status", "Unexpected download response.", request, http_status=status)
        _discard_partial(request, failure=error)
        raise error


def _verify_payload(request):
    partial = _adjacent(request, ".tmp")
    if request["page"] and partial.stat().st_size > _PAGE_LIMIT:
        raise _error("http_page_too_large", "Downloaded page exceeds the size limit.", request)

    _check_size(request, partial.stat().st_size)
    digest = _sha256(partial)
    expected = request["expected_sha256"]
    if expected is not None and digest != expected:
        raise _error(
            "http_checksum_mismatch", "Downloaded file differs from the expected SHA-256.", request,
            expected_sha256=expected, observed_sha256=digest,
        )

    if request.get("expected_md5") is not None:
        with partial.open("rb") as source:
            observed = hashlib.file_digest(source, "md5").hexdigest()

        if observed != request["expected_md5"]:
            raise _error("http_md5_mismatch", "Downloaded file differs from the expected MD5.", request,
                         expected_md5=request["expected_md5"], observed_md5=observed)

    return digest


def _check_size(request, observed):
    expected = request.get("expected_bytes")

    if expected is not None and observed != expected:
        raise _error("http_size_mismatch", "Downloaded file differs from the expected byte count.", request,
                     expected_bytes=expected, observed_bytes=observed)


def _publish(request, response, digest):
    # Phase 1: Save transfer evidence before making the payload visible.
    receipt = _receipt(request, response, digest)
    _write_json(_adjacent(request, ".download.json"), receipt)

    # Phase 2: Atomically publish on the same filesystem and remove scratch files.
    _adjacent(request, ".tmp").replace(request["destination"])
    verification.record(request["destination"], digest, md5=request.get("expected_md5"))
    _discard_partial(request)
    ranges.cleanup(request)
    return request["destination"]


def _receipt(request, response, digest):
    headers = _adjacent(request, ".headers.tmp").read_text(encoding="iso-8859-1")
    receipt = {
        "schema": 1,
        "source_url": request["url"],
        "final_url": response.get("url_effective"),
        "retrieved_at": datetime.now(timezone.utc).isoformat(),
        "http_status": response.get("http_code"),
        "response_headers": headers,
        "bytes": _adjacent(request, ".tmp").stat().st_size,
        "sha256": digest,
        "page": request["page"],
    }

    if request.get("expected_md5") is not None:
        receipt["md5"] = request["expected_md5"]

    if response.get("range_transport"):
        receipt["range_transport"] = response["range_transport"]

    return receipt


def _discard_unresumable(request, *, failure=None):
    if request["resume"]:
        return

    _discard_partial(request, failure=failure)


def _discard_partial(request, *, failure=None):
    files.delete_files((_adjacent(request, suffix) for suffix in (".tmp", ".tmp.json", ".tmp.json.tmp", ".headers.tmp")),
                       failure=failure)


def _discard_download(request, *, failure):
    """Remove this owner's rejected payload and every associated receipt/stamp."""
    suffixes = ("", ".tmp", ".tmp.json", ".tmp.json.tmp", ".headers.tmp", ".download.json",
                ".download.json.tmp", ".verified.json", ".verified.json.tmp")
    files.delete_files((_adjacent(request, suffix) for suffix in suffixes), failure=failure)
    ranges.cleanup(request)


def _adjacent(request, suffix):
    destination = request["destination"]
    return destination.with_name(destination.name + suffix)


def _read_json(path):
    if not path.exists():
        return None

    try:
        content = json.loads(path.read_text(encoding="utf-8"))
    except (ValueError, UnicodeError):
        return None
    if not isinstance(content, dict):
        return None

    return content


def _write_json(path, content):
    files.write_json(path, content)


def _sha256(path):
    with path.open("rb") as source:
        digest = hashlib.file_digest(source, "sha256")

    return digest.hexdigest()


def _error(code, message, request=None, **details):
    context = dict(details)
    if request is not None:
        context.update(url=request["url"], destination=str(request["destination"]))

    return ValueError({"code": code, "message": message, "context": context})
