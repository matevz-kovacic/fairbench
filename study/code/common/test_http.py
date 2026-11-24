"""Exercise curl against broken HTTP transfers, including late stalls and restarts."""

import hashlib
import json
import os
import random
import socket
import subprocess
import tempfile
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch

from . import files, http, verification


class RecoveryTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.target = Path(temporary.name) / "archive.bin"
        self.payload = bytes(range(256)) * 1024
        self.pin = hashlib.sha256(self.payload).hexdigest()
        self.requests = []
        self.mode = "disconnect"
        self.disconnect_at = None
        self.chunk_delay = 0
        owner = self

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):
                start = int(self.headers.get("Range", "bytes=0-").split("=")[1].split("-")[0])
                owner.requests.append(start)
                first = len(owner.requests) == 1

                if owner.mode == "forbidden":
                    self.send_error(403)

                    return

                self.send_response(206 if start else 200)
                self.send_header("Content-Length", str(len(owner.payload) - start))

                if start:
                    self.send_header("Content-Range", f"bytes {start}-{len(owner.payload)-1}/{len(owner.payload)}")

                self.end_headers()

                if first and owner.mode in {"disconnect", "stall"}:
                    stop = owner.disconnect_at if owner.disconnect_at is not None else len(owner.payload) // 2
                    self.wfile.write(owner.payload[:stop])
                    self.wfile.flush()

                    if owner.mode == "stall":
                        time.sleep(4)

                    self.connection.shutdown(socket.SHUT_WR)

                    return

                if owner.chunk_delay:
                    for index in range(start, len(owner.payload), 65536):
                        self.wfile.write(owner.payload[index:index + 65536])
                        self.wfile.flush()
                        time.sleep(owner.chunk_delay)

                else:
                    self.wfile.write(owner.payload[start:])

            def log_message(self, *args):
                pass

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)
        self.url = f"http://127.0.0.1:{self.server.server_port}/archive.bin"
        delay = patch.object(http, "_RETRY_DELAY", 0)
        delay.start()
        self.addCleanup(delay.stop)

    def test_broken_connection_resumes_and_completed_file_is_reused(self):
        http.download_file(self.url, self.target, expected_sha256=self.pin)

        with patch.object(files, "digest", side_effect=AssertionError("unchanged download was rehashed")):
            http.download_file(self.url, self.target, expected_sha256=self.pin)
            self.assertEqual(verification.identity(self.target)["sha256"], self.pin)
        self.assertEqual(self.requests, [0, len(self.payload) // 2])
        self.assertEqual(self.target.read_bytes(), self.payload)
        self.assertEqual(list(self.target.parent.glob("*.tmp*")), [])
        receipt = json.loads(self.target.with_name("archive.bin.download.json").read_text())
        self.assertEqual(receipt["sha256"], self.pin)

    def test_hash_is_checked_before_payload_publication(self):
        digest = http._sha256
        checked = []

        def before_publication(path):
            self.assertFalse(self.target.exists())
            self.assertEqual(path.name, "archive.bin.tmp")
            checked.append(path)

            return digest(path)

        with patch.object(http, "_sha256", side_effect=before_publication):
            http.download_file(self.url, self.target, expected_sha256=self.pin)

        self.assertEqual(len(checked), 1)
        saved = files.read_json(self.target.with_name("archive.bin.verified.json"))
        self.assertEqual(saved, verification.stamp(self.target, self.pin))

    def test_legacy_receipt_is_verified_once_then_upgraded(self):
        http.download_file(self.url, self.target, expected_sha256=self.pin)
        path = self.target.with_name("archive.bin.download.json")
        receipt = path.read_bytes()
        self.target.with_name("archive.bin.verified.json").unlink()

        with patch.object(files, "digest", wraps=files.digest) as digest:
            http.download_file(self.url, self.target, expected_sha256=self.pin)
            http.download_file(self.url, self.target, expected_sha256=self.pin)
            digest.assert_called_once_with(self.target)

        self.assertEqual(len(self.requests), 2)
        self.assertEqual(path.read_bytes(), receipt)

    def test_same_size_modified_payload_is_rejected_without_overwriting(self):
        http.download_file(self.url, self.target, expected_sha256=self.pin)
        changed = b"X" + self.payload[1:]
        self.target.write_bytes(changed)
        state = self.target.stat()
        os.utime(self.target, ns=(state.st_atime_ns, state.st_mtime_ns + 2_000_000_000))

        with self.assertRaises(ValueError):
            http.download_file(self.url, self.target, expected_sha256=self.pin)

        self.assertEqual(self.target.read_bytes(), changed)

    def test_changed_metadata_with_unchanged_bytes_refreshes_verification(self):
        http.download_file(self.url, self.target, expected_sha256=self.pin)
        state = self.target.stat()
        os.utime(self.target, ns=(state.st_atime_ns, state.st_mtime_ns + 2_000_000_000))

        with patch.object(files, "digest", wraps=files.digest) as digest:
            http.download_file(self.url, self.target, expected_sha256=self.pin)
            http.download_file(self.url, self.target, expected_sha256=self.pin)
            digest.assert_called_once_with(self.target)

    def test_unchanged_receipt_cannot_override_a_different_requested_pin(self):
        http.download_file(self.url, self.target, expected_sha256=self.pin)

        with self.assertRaises(ValueError):
            http.download_file(self.url, self.target, expected_sha256="0" * 64)

    def test_wrong_download_checksum_never_publishes_the_file(self):
        with self.assertRaises(ValueError):
            http.download_file(self.url, self.target, expected_sha256="0" * 64)

        self.assertFalse(self.target.exists())
        self.assertFalse(self.target.with_name("archive.bin.download.json").exists())

    def test_wrong_md5_removes_payload_receipts_and_scratch_then_retry_succeeds(self):
        self.mode = "complete"

        for suffix in (".download.json", ".download.json.tmp", ".verified.json", ".verified.json.tmp"):
            self.target.with_name(self.target.name + suffix).write_text("unfinished prior publication")

        with self.assertRaisesRegex(ValueError, "expected MD5"):
            http.download_file(self.url, self.target, expected_sha256=self.pin, expected_md5="0" * 32)

        self.assertEqual(list(self.target.parent.iterdir()), [])
        md5 = hashlib.md5(self.payload).hexdigest()
        result = http.download_file(self.url, self.target, expected_sha256=self.pin,
                                    expected_md5=md5, expected_bytes=len(self.payload))
        self.assertEqual(result.read_bytes(), self.payload)
        self.assertEqual(self.requests, [0, 0])

    def test_wrong_size_is_rejected_before_hashing_or_publication(self):
        self.mode = "complete"

        with patch.object(http, "_sha256", side_effect=AssertionError("invalid size was hashed")):
            with self.assertRaisesRegex(ValueError, "byte count"):
                http.download_file(self.url, self.target, expected_bytes=len(self.payload) + 1)

        self.assertEqual(list(self.target.parent.iterdir()), [])

    def test_md5_is_verified_before_publication_and_not_repeated_on_reuse(self):
        self.mode = "complete"
        md5 = hashlib.md5(self.payload).hexdigest()
        digest = hashlib.file_digest
        checked = []

        def before_publication(stream, algorithm):
            if algorithm == "md5":
                self.assertFalse(self.target.exists())
                self.assertEqual(Path(stream.name).name, "archive.bin.tmp")
                checked.append(algorithm)

            return digest(stream, algorithm)

        with patch.object(hashlib, "file_digest", side_effect=before_publication):
            http.download_file(self.url, self.target, expected_md5=md5.upper(), expected_bytes=len(self.payload))

        self.assertEqual(checked, ["md5"])

        with patch.object(hashlib, "file_digest", side_effect=AssertionError("verified file was rehashed")):
            http.download_file(self.url, self.target, expected_md5=md5, expected_bytes=len(self.payload))
            verification.identity(self.target)
            http.download_file(self.url, self.target, expected_md5=md5, expected_bytes=len(self.payload))

        self.assertEqual(self.requests, [0])
        self.assertEqual(files.read_json(self.target.with_name("archive.bin.download.json"))["md5"], md5)

    def test_legacy_md5_is_checked_once_without_changing_provenance_receipt(self):
        self.mode = "complete"
        http.download_file(self.url, self.target, expected_sha256=self.pin)
        receipt = self.target.with_name("archive.bin.download.json").read_bytes()
        md5 = hashlib.md5(self.payload).hexdigest()

        with patch.object(hashlib, "file_digest", wraps=hashlib.file_digest) as digest:
            http.download_file(self.url, self.target, expected_md5=md5)
            verification.identity(self.target)
            http.download_file(self.url, self.target, expected_md5=md5)

        self.assertEqual(digest.call_count, 1)
        self.assertEqual(digest.call_args.args[1], "md5")
        self.assertEqual(self.target.with_name("archive.bin.download.json").read_bytes(), receipt)
        self.assertEqual(self.requests, [0])

    def test_old_cached_download_rejected_by_added_constraints_is_removed(self):
        self.mode = "complete"

        for constraints in ({"expected_md5": "0" * 32}, {"expected_bytes": len(self.payload) + 1}):
            with self.subTest(constraints=constraints):
                http.download_file(self.url, self.target)

                with self.assertRaises(ValueError):
                    http.download_file(self.url, self.target, **constraints)

                self.assertEqual(list(self.target.parent.iterdir()), [])

    def test_cleanup_failure_preserves_checksum_error_and_attempts_remaining_files(self):
        self.mode = "complete"
        delete = files.delete_file

        def locked_payload(path, **options):
            if Path(path).name == "archive.bin.tmp":
                raise OSError("locked payload")

            return delete(path, **options)

        with patch.object(files, "delete_file", side_effect=locked_payload):
            with self.assertRaisesRegex(ValueError, "expected MD5") as raised:
                http.download_file(self.url, self.target, expected_md5="0" * 32)

        self.assertIn("locked payload", raised.exception.__notes__[0])
        self.assertEqual([path.name for path in self.target.parent.iterdir()], ["archive.bin.tmp"])

    def test_publication_failure_removes_completed_payload_and_receipts(self):
        self.mode = "complete"

        with patch.object(verification, "record", side_effect=OSError("stamp write failed")):
            with self.assertRaisesRegex(ValueError, "http_io_failed"):
                http.download_file(self.url, self.target, expected_sha256=self.pin)

        self.assertEqual(list(self.target.parent.iterdir()), [])

    def test_interrupt_retains_only_sha_pinned_transfer_partials(self):
        for pinned in (False, True):
            def interrupt(request, offset):
                self.target.with_name("archive.bin.tmp").write_bytes(self.payload[:100])
                self.target.with_name("archive.bin.headers.tmp").write_text("partial headers")
                raise KeyboardInterrupt()

            with self.subTest(pinned=pinned), patch.object(http, "_transfer", side_effect=interrupt):
                with self.assertRaises(KeyboardInterrupt):
                    http.download_file(self.url, self.target, expected_sha256=self.pin if pinned else None)

            self.assertFalse(self.target.exists())

            if pinned:
                self.assertEqual(self.target.with_name("archive.bin.tmp").read_bytes(), self.payload[:100])

            else:
                self.assertEqual(list(self.target.parent.iterdir()), [])

    def test_invalid_constraints_do_not_touch_downloads(self):
        for constraints in ({"expected_md5": "invalid"}, {"expected_md5": ""}, {"expected_bytes": -1},
                            {"expected_bytes": True}, {"expected_bytes": "123"}):
            with self.subTest(constraints=constraints):
                with self.assertRaises(ValueError):
                    http.download_file(self.url, self.target, **constraints)

        self.assertEqual(self.requests, [])
        self.assertEqual(list(self.target.parent.iterdir()), [])

    def test_large_resumed_file_preserves_every_byte(self):
        # Small repetitive payloads missed append corruption on Docker/Windows.
        self.payload = random.Random(20261025).randbytes(32 * 2**20)
        self.pin = hashlib.sha256(self.payload).hexdigest()
        self.disconnect_at = 16 * 2**20 + 32768

        with patch.object(http, "_RETRIES", 0):
            with self.assertRaises(ValueError):
                http.download_file(self.url, self.target, expected_sha256=self.pin)

        partial = self.target.with_name("archive.bin.tmp")
        self.assertEqual(partial.read_bytes(), self.payload[:self.disconnect_at])
        self.chunk_delay = 0.002
        finished = threading.Event()

        def observe_size():
            while not finished.wait(0.005):
                try:
                    partial.stat()

                except FileNotFoundError:
                    pass

        observer = threading.Thread(target=observe_size, daemon=True)
        observer.start()

        try:
            http.download_file(self.url, self.target, expected_sha256=self.pin)

        finally:
            finished.set()
            observer.join()

        self.assertEqual(self.requests, [0, self.disconnect_at])
        self.assertEqual(self.target.read_bytes(), self.payload)

    def test_real_low_speed_timeout_resumes(self):
        self.mode = "stall"
        events = []

        with patch.object(http, "_STALL_TIMEOUT", 1), http.observe_transfers(events.append):
            http.download_file(self.url, self.target, expected_sha256=self.pin)

        self.assertEqual(self.requests, [0, len(self.payload) // 2])
        self.assertEqual(self.target.read_bytes(), self.payload)
        self.assertTrue(any(event["status"] == "retrying" for event in events))
        self.assertTrue(any(event["total_bytes"] == len(self.payload) for event in events))
        self.assertEqual(events[-1]["status"], "complete")

    def test_unreadable_live_headers_do_not_abort_the_download(self):
        self.mode = "complete"
        self.chunk_delay = 0.6
        read = Path.read_text
        failures = []
        events = []

        def unavailable_once(path, *arguments, **options):
            if path.name.endswith(".headers.tmp") and not failures:
                failures.append(path)
                raise OSError(61, "No data available")

            return read(path, *arguments, **options)

        with patch.object(Path, "read_text", unavailable_once), http.observe_transfers(events.append):
            http.download_file(self.url, self.target, expected_sha256=self.pin)

        self.assertEqual(len(failures), 1)
        self.assertTrue(any(event["status"] == "downloading" and event["total_bytes"] is None for event in events))
        self.assertEqual(events[-1]["status"], "complete")
        self.assertEqual(self.requests, [0])
        self.assertEqual(self.target.read_bytes(), self.payload)
        self.assertEqual(list(self.target.parent.glob("*.tmp*")), [])
        receipt = files.read_json(self.target.with_name("archive.bin.download.json"))
        self.assertIn("Content-Length: " + str(len(self.payload)), receipt["response_headers"])
        self.assertEqual(receipt["sha256"], self.pin)

    def test_unavailable_progress_size_does_not_abort_a_verified_download(self):
        self.mode = "complete"
        self.chunk_delay = 0.6
        events = []

        with patch.object(http, "_partial_size", side_effect=OSError(61, "No data available")) as sample, \
                http.observe_transfers(events.append):
            http.download_file(self.url, self.target, expected_sha256=self.pin)

        self.assertGreaterEqual(sample.call_count, 2)
        self.assertEqual([event["status"] for event in events], ["complete"])
        self.assertEqual(self.target.read_bytes(), self.payload)
        self.assertEqual(verification.identity(self.target)["sha256"], self.pin)
        self.assertEqual(list(self.target.parent.glob("*.tmp*")), [])

    def test_observer_io_errors_do_not_abort_resume_or_publication(self):
        events = []

        def unavailable_display(event):
            events.append(event)
            raise PermissionError("status file unavailable")

        with http.observe_transfers(unavailable_display):
            http.download_file(self.url, self.target, expected_sha256=self.pin)

        self.assertEqual(self.requests, [0, len(self.payload) // 2])
        self.assertEqual(self.target.read_bytes(), self.payload)
        self.assertEqual([event["status"] for event in events], ["retrying", "verifying", "complete"])
        self.assertEqual(list(self.target.parent.glob("*.tmp*")), [])

    def test_unreadable_receipt_headers_still_reject_and_clean_the_download(self):
        self.mode = "complete"
        read = Path.read_text
        events = []

        def unavailable_headers(path, *arguments, **options):
            if path.name.endswith(".headers.tmp"):
                raise OSError(61, "No data available")

            return read(path, *arguments, **options)

        with patch.object(Path, "read_text", unavailable_headers), http.observe_transfers(events.append):
            with self.assertRaisesRegex(ValueError, "http_io_failed") as raised:
                http.download_file(self.url, self.target, expected_sha256=self.pin)

        self.assertEqual(raised.exception.__cause__.errno, 61)
        self.assertEqual(events[-1]["status"], "verifying")
        self.assertIsNone(events[-1]["total_bytes"])
        self.assertEqual(list(self.target.parent.iterdir()), [])

    def test_known_size_does_not_require_live_header_reads(self):
        request = http._validate_request(self.url, self.target, self.pin, True, False,
                                         expected_bytes=len(self.payload))
        events = []

        with patch.object(Path, "read_text", side_effect=OSError(61, "No data available")) as read, \
                http.observe_transfers(events.append):
            http._progress(request, "downloading", received=100)

        read.assert_not_called()
        self.assertEqual(events[0]["total_bytes"], len(self.payload))
        self.assertEqual(events[0]["received_bytes"], 100)

    def test_interrupt_during_progress_kills_and_reaps_curl(self):
        request = http._validate_request(self.url, self.target, self.pin, True, False)
        interruption = KeyboardInterrupt()

        def interrupt(event):
            raise interruption

        with patch.object(http.subprocess, "Popen") as start, http.observe_transfers(interrupt):
            process = start.return_value
            process.communicate.side_effect = [subprocess.TimeoutExpired("curl", 1), (None, b"")]
            process.poll.return_value = None

            with self.target.with_name("archive.bin.tmp").open("wb") as destination:
                with self.assertRaises(KeyboardInterrupt) as raised:
                    http._receive(["curl"], request, destination, 0, 10)

        self.assertIs(raised.exception, interruption)
        process.kill.assert_called_once()
        self.assertEqual(process.communicate.call_count, 2)

    def test_exhausted_attempt_retains_partial_for_the_next_invocation(self):
        with patch.object(http, "_RETRIES", 0):
            with self.assertRaises(ValueError):
                http.download_file(self.url, self.target, expected_sha256=self.pin)

        self.assertFalse(self.target.exists())
        self.assertEqual(self.target.with_name("archive.bin.tmp").read_bytes(), self.payload[:len(self.payload) // 2])
        http.download_file(self.url, self.target, expected_sha256=self.pin)
        self.assertEqual(self.requests, [0, len(self.payload) // 2])

    def test_attempt_time_limit_resumes_within_the_overall_retry_budget(self):
        self.mode = "stall"

        with patch.object(http, "_FILE_TIMEOUT", 1):
            http.download_file(self.url, self.target, expected_sha256=self.pin)

        self.assertEqual(self.requests, [0, len(self.payload) // 2])
        self.assertEqual(self.target.read_bytes(), self.payload)

    def test_unpinned_transfer_restarts_without_combining_unverified_versions(self):
        http.download_file(self.url, self.target)
        self.assertEqual(self.requests, [0, 0])
        self.assertEqual(self.target.read_bytes(), self.payload)

    def test_permanent_http_error_is_not_retried(self):
        self.mode = "forbidden"

        with self.assertRaises(ValueError):
            http.download_file(self.url, self.target, expected_sha256=self.pin)

        self.assertEqual(self.requests, [0])
        self.assertFalse(self.target.exists())

    def test_unknown_range_total_does_not_report_remaining_bytes_as_full_size(self):
        self.target.with_name("archive.bin.headers.tmp").write_text(
            "HTTP/1.1 206 Partial Content\r\nContent-Range: bytes 100-999/*\r\nContent-Length: 900\r\n\r\n", newline="")
        request = http._validate_request(self.url, self.target, self.pin, True, False)
        events = []

        with http.observe_transfers(events.append):
            http._progress(request, "downloading")

        self.assertIsNone(events[0]["total_bytes"])

    def test_stall_after_five_minutes_still_gets_a_resuming_attempt(self):
        clock = [0]
        starts = []

        def transfer(request, offset):
            starts.append(offset)
            clock[0] += 300

            if len(starts) == 1:
                self.target.with_name("archive.bin.tmp").write_bytes(self.payload[:100])

                return subprocess.CompletedProcess([], 28, b"", b"low speed timeout"), {"http_code": 200}

            self.target.with_name("archive.bin.tmp").write_bytes(self.payload)
            self.target.with_name("archive.bin.headers.tmp").write_text("HTTP/1.1 206 Partial Content\r\n")

            return subprocess.CompletedProcess([], 0, b"", b""), {"http_code": 206}

        with patch.object(http, "_invoke_curl", side_effect=transfer), patch.object(http.time, "monotonic", side_effect=lambda: clock[0]):
            http.download_file(self.url, self.target, expected_sha256=self.pin)

        self.assertEqual(starts, [0, 100])
        self.assertEqual(self.target.read_bytes(), self.payload)
