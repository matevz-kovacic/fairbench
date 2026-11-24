"""Unit: common.ranges — optional parallel curl transport for SHA-pinned files.

Each worker owns one byte-range file. Exact Content-Range and length checks
precede publication of a part; the caller verifies the assembled whole-file
SHA-256 before publishing a download. Existing sequential prefixes and verified
parts survive interruption. Unsupported ranges fall back to the serial caller.
Transport configuration comes from the caller, never from remote metadata.
"""

from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import time


def transfer(request, offset, policy):

    # Phase 1: Probe range support without replacing the existing partial file.
    probe = _probe(request, policy)

    if probe is None:
        return None

    total, response, headers = probe

    if total > request.get("transfer_max_bytes", total):
        raise _error("range_storage_limit", "Archive exceeds the admitted download space.")

    if total == offset:
        _adjacent(request, ".headers.tmp").write_text(headers, encoding="iso-8859-1")

        return response

    if total - offset < policy["minimum_bytes"]:
        return None

    # Phase 2: Fetch independent pieces, retaining completed work on failure.
    directory = _workspace(request, offset, total)
    jobs = _jobs(offset, total, policy["part_bytes"])

    with ThreadPoolExecutor(max_workers=policy["workers"]) as pool:
        list(pool.map(lambda span: _part(request, span, total, directory, policy), jobs))

    # Phase 3: Assemble without damaging the resumable prefix, then hand off verification.
    _assemble(request, directory, jobs, offset, total, policy)
    _adjacent(request, ".headers.tmp").write_text(headers, encoding="iso-8859-1")
    response["range_transport"] = {"workers": policy["workers"], "parts": len(jobs), "reused_prefix_bytes": offset}

    return response


def validate(policy):

    if not isinstance(policy, dict):
        raise _error("range_policy_invalid", "Range policy must be a mapping.")

    for key in ("workers", "minimum_bytes", "part_bytes", "timeout_seconds", "connect_timeout_seconds", "attempts", "retry_delay_seconds", "copy_buffer_bytes"):

        if type(policy.get(key)) is not int or policy[key] <= 0:
            raise _error("range_policy_invalid", "Range settings must be positive integers.", field=key)

    return dict(policy)


def cleanup(request):
    directory = _adjacent(request, ".ranges")

    if not directory.exists():
        return

    if directory.is_symlink():
        raise _error("range_unsafe_path", "Range directory cannot be a link.")

    owned = list(directory.iterdir())

    for path in owned:
        known = path.name in ("request.json", "request.json.tmp", "assembled.tmp")
        known = known or re.fullmatch(r"\d+-\d+\.(bin|partial|headers|json|json\.tmp)", path.name) is not None

        if not known or path.is_symlink() or not path.is_file():
            raise _error("range_unsafe_path", "Refusing to clean an unowned range workspace.", path=str(path))

    for path in owned:
        path.unlink()

    directory.rmdir()


def _probe(request, policy):
    header = _adjacent(request, ".range-probe.headers")
    result, response = _curl(request, 0, 0, os.devnull, header, policy)

    try:
        headers = header.read_text(encoding="iso-8859-1") if header.exists() else ""
        match = _range(headers)

        if result.returncode != 0 or response.get("http_code") != 206 or match is None:
            return None

        first, last, total = match

        # Globus can return a valid byte range with an unknown total ("/*").
        # Only an independently pinned size and whole-file SHA may supply that
        # missing total; HTTP metadata alone must never invent the file length.
        if total is None:
            total = _pinned_total(request)

        if first != 0 or last != 0 or total is None or total <= 0:
            return None

        expected = request.get("expected_bytes")

        if expected is not None and expected != total:
            raise _error("range_size_changed", "Server size differs from the pinned byte count.", expected=expected, observed=total)

        return total, response, headers

    finally:
        header.unlink(missing_ok=True)


def _workspace(request, offset, total):
    directory = _adjacent(request, ".ranges")

    if directory.is_symlink():
        raise _error("range_unsafe_path", "Range directory cannot be a link.")

    directory.mkdir(exist_ok=True)
    identity = {"url": request["url"], "sha256": request["expected_sha256"], "prefix_bytes": offset, "total_bytes": total}
    manifest = directory / "request.json"

    if manifest.exists():

        if json.loads(manifest.read_text(encoding="utf-8")) != identity:
            raise _error("range_request_changed", "Saved range parts belong to another download state.")

        return directory

    _json(manifest, identity)

    return directory


def _jobs(offset, total, part_bytes):

    return [(first, min(first + part_bytes, total) - 1) for first in range(offset, total, part_bytes)]


def _part(request, span, total, directory, policy):
    first, last = span
    path = directory / (str(first) + "-" + str(last) + ".bin")
    receipt = path.with_suffix(".json")

    if _reusable(path, receipt, last - first + 1):
        _progress(path, "reused", last - first + 1, 0)

        return

    partial = path.with_suffix(".partial")
    header = path.with_suffix(".headers")

    for attempt in range(policy["attempts"]):
        started = time.monotonic()
        result, response = _curl(request, first, last, partial, header, policy)
        headers = header.read_text(encoding="iso-8859-1") if header.exists() else ""
        count = partial.stat().st_size if partial.exists() else 0
        observed = _range(headers)
        exact = response.get("http_code") == 206 and _matches(request, observed, first, last, total)

        if result.returncode == 0 and exact and count == last - first + 1:
            digest = _digest(partial)
            _json(receipt, {"first": first, "last": last, "total": total, "sha256": digest, "bytes": count, "response": response})
            partial.replace(path)
            _progress(path, "complete", count, time.monotonic() - started)

            return

        if attempt + 1 < policy["attempts"]:
            time.sleep(policy["retry_delay_seconds"])

    raise _error("range_transfer_failed", "A byte range failed transport or exact-range verification.", first=first, last=last, exit=result.returncode, response=response)


def _reusable(path, receipt, expected):

    if path.is_symlink() or receipt.is_symlink():
        raise _error("range_unsafe_path", "Range payload and receipt cannot be links.")

    if not path.exists() or not receipt.exists():
        return False

    record = json.loads(receipt.read_text(encoding="utf-8"))

    return path.stat().st_size == expected and record.get("bytes") == expected and record.get("sha256") == _digest(path)


def _curl(request, first, last, destination, header, policy):
    executable = shutil.which("curl")

    if executable is None:
        raise _error("http_curl_missing", "curl is required for range transfers.")

    protocols = "=https" if request["url"].startswith("https:") else "=http,https"
    arguments = [executable, "--disable", "--silent", "--show-error", "--fail", "--location", "--max-redirs", "10",
                 "--proto", "=http,https", "--proto-redir", protocols, "--header", "Accept-Encoding: identity",
                 "--connect-timeout", str(policy["connect_timeout_seconds"]), "--max-time", str(policy["timeout_seconds"]),
                 "--range", str(first) + "-" + str(last), "--max-filesize", str(last - first + 1),
                 "--output", str(destination), "--dump-header", str(header), "--write-out", "%{json}", "--url", request["url"]]
    result = subprocess.run(arguments, capture_output=True, timeout=policy["timeout_seconds"] + policy["connect_timeout_seconds"])

    try:
        response = json.loads(result.stdout)

    except (ValueError, UnicodeError):
        response = {}

    return result, response if isinstance(response, dict) else {}


def _range(headers):
    final = headers.strip().replace("\r\n", "\n").split("\n\n")[-1]
    match = re.search(r"(?im)^content-range:\s*bytes (\d+)-(\d+)/(\d+|\*)\s*$", final)

    if match is None:
        return None

    first, last, total = match.groups()

    return int(first), int(last), None if total == "*" else int(total)


def _pinned_total(request):
    total = request.get("expected_bytes")
    digest = request.get("expected_sha256")

    if type(total) is not int or total <= 0 or not digest:
        return None

    return total


def _matches(request, observed, first, last, total):

    if observed is None or observed[:2] != (first, last):
        return False

    if observed[2] is not None:
        return observed[2] == total

    return _pinned_total(request) == total


def _assemble(request, directory, jobs, offset, total, policy):
    prefix = _adjacent(request, ".tmp")
    assembled = directory / "assembled.tmp"

    if (prefix.stat().st_size if prefix.exists() else 0) != offset:
        raise _error("range_prefix_changed", "Sequential prefix changed during range transfer.")

    with assembled.open("wb") as output:

        if offset:
            _copy(prefix, output, policy["copy_buffer_bytes"])

        for first, last in jobs:
            _copy(directory / (str(first) + "-" + str(last) + ".bin"), output, policy["copy_buffer_bytes"])

        output.flush()
        os.fsync(output.fileno())

    if assembled.stat().st_size != total:
        raise _error("range_assembly_incomplete", "Assembled length differs from the server total.")

    assembled.replace(prefix)


def _copy(path, output, buffer_bytes):

    with path.open("rb") as source:
        shutil.copyfileobj(source, output, length=buffer_bytes)


def _digest(path):

    with path.open("rb") as source:
        return hashlib.file_digest(source, "sha256").hexdigest()


def _json(path, value):
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(json.dumps(value, sort_keys=True) + "\n", encoding="utf-8")
    temporary.replace(path)


def _adjacent(request, suffix):
    path = request["destination"]

    return path.with_name(path.name + suffix)


def _progress(path, status, count, seconds):
    print(json.dumps({"phase": "range_download", "part": path.name, "status": status,
                      "bytes": count, "bytes_per_second": round(count / seconds) if seconds else 0,
                      "at": datetime.now(timezone.utc).isoformat()}), flush=True)


def _error(code, message, **context):

    return ValueError({"code": code, "message": message, "context": context})
