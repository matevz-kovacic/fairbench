"""Unit: Real-curl regressions for common-file concurrency and range recovery.

Only a local HTTP fixture is used. Assert exact bytes, range semantics, completed
part reuse, old-prefix reuse, safe serial fallback, and whole-file verification.
The production common-data path is checked separately from catalogue downloads.
"""

import hashlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

from common import http


POLICY = {"workers": 4, "minimum_bytes": 1024, "part_bytes": 65536, "timeout_seconds": 10,
          "connect_timeout_seconds": 2, "attempts": 1, "retry_delay_seconds": 1, "copy_buffer_bytes": 4096}


class RangeTransportTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        env = patch.dict(os.environ, {"FAIRBENCH_PARALLEL_DOWNLOADS": "1", "FAIRBENCH_DOWNLOAD_CONTROL": str(self.root / "control"), "FAIRBENCH_DOWNLOAD_RESERVE_BYTES": "0"})
        env.start()
        self.addCleanup(env.stop)
        self.target = self.root / "file.bin"
        self.payload = bytes(range(256)) * 2048
        self.pin = hashlib.sha256(self.payload).hexdigest()
        self.mode = "valid"
        self.requests = []
        self.active = 0
        self.peak = 0
        self.lock = threading.Lock()
        owner = self

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):
                requested = self.headers.get("Range")
                first, last = 0, len(owner.payload) - 1

                if requested:
                    start, stop = requested.removeprefix("bytes=").split("-")
                    first, last = int(start), int(stop) if stop else last

                with owner.lock:
                    owner.requests.append((first, last))
                    owner.active += 1
                    owner.peak = max(owner.peak, owner.active)

                try:
                    self._respond(requested, first, last)

                except (BrokenPipeError, ConnectionResetError):
                    pass

                finally:

                    with owner.lock:
                        owner.active -= 1

            def _respond(self, requested, first, last):

                if owner.mode == "fail_one" and first == POLICY["part_bytes"]:
                    self.send_error(503)

                    return

                serial = not requested or owner.mode == "ignore_ranges"

                if serial:
                    first, last = 0, len(owner.payload) - 1

                chunk = owner.payload[first:last + 1]

                if owner.mode in ("corrupt", "unknown_corrupt") and last > 0:
                    chunk = b"X" + chunk[1:]

                self.send_response(200 if serial else 206)
                self.send_header("Content-Length", str(len(chunk)))

                if not serial:
                    wrong = owner.mode in ("wrong_range", "unknown_wrong_range") and last > 0
                    claim = first + 1 if wrong else first
                    total = "*" if owner.mode.startswith("unknown") else str(len(owner.payload))
                    self.send_header("Content-Range", f"bytes {claim}-{last}/{total}")

                self.end_headers()
                time.sleep(0.02)
                self.wfile.write(chunk)

            def log_message(self, *arguments):
                pass

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.addCleanup(self.close_server)
        self.url = f"http://127.0.0.1:{self.server.server_port}/file"

    def close_server(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join()

    def download(self):

        return http.download_file(self.url, self.target, expected_sha256=self.pin,
                                  expected_bytes=len(self.payload), parallel=POLICY)

    def test_parallel_ranges_reuse_sequential_prefix_and_publish_exact_bytes(self):
        prefix = 32768
        Path(str(self.target) + ".tmp").write_bytes(self.payload[:prefix])
        Path(str(self.target) + ".tmp.json").write_text(json.dumps({"url": self.url, "sha256": self.pin}))
        self.download()
        self.assertEqual(self.target.read_bytes(), self.payload)
        self.assertGreaterEqual(self.peak, 2)
        self.assertTrue(all(first >= prefix or last == 0 for first, last in self.requests))
        self.assertFalse(Path(str(self.target) + ".ranges").exists())
        previous = list(self.requests)
        self.download()
        self.assertEqual(self.requests, previous)

    def test_interrupted_run_reuses_completed_parts(self):
        self.mode = "fail_one"

        with self.assertRaises(ValueError):
            self.download()

        directory = Path(str(self.target) + ".ranges")
        completed = {tuple(map(int, path.stem.split("-"))) for path in directory.glob("*.bin")}
        self.assertTrue(completed)
        self.assertFalse(self.target.exists())
        self.requests.clear()
        self.mode = "valid"
        self.download()
        self.assertFalse(completed.intersection(self.requests))
        self.assertEqual(self.target.read_bytes(), self.payload)

    def test_unknown_total_uses_pinned_size_and_hash_with_parallel_prefix_reuse(self):
        self.mode = "unknown_total"
        prefix = 32768
        Path(str(self.target) + ".tmp").write_bytes(self.payload[:prefix])
        identity = {"url": self.url, "sha256": self.pin}
        Path(str(self.target) + ".tmp.json").write_text(json.dumps(identity))
        self.download()
        receipt = json.loads(Path(str(self.target) + ".download.json").read_text())
        self.assertEqual(self.target.read_bytes(), self.payload)
        self.assertGreaterEqual(self.peak, 2)
        self.assertEqual(receipt["range_transport"]["reused_prefix_bytes"], prefix)
        self.assertEqual(receipt["sha256"], self.pin)
        self.assertTrue(all(first >= prefix or last == 0 for first, last in self.requests))

    def test_unknown_total_without_pinned_size_falls_back_to_verified_serial(self):
        self.mode = "unknown_total"
        http.download_file(self.url, self.target, expected_sha256=self.pin, parallel=POLICY)
        receipt = json.loads(Path(str(self.target) + ".download.json").read_text())
        self.assertEqual(self.target.read_bytes(), self.payload)
        self.assertNotIn("range_transport", receipt)
        self.assertEqual(self.peak, 1)

    def test_unknown_total_does_not_weaken_range_or_whole_file_checks(self):

        for mode in ("unknown_wrong_range", "unknown_corrupt"):

            with self.subTest(mode=mode):
                self.mode = mode
                self.target = self.root / (mode + ".bin")

                with self.assertRaises(ValueError):
                    self.download()

                self.assertFalse(self.target.exists())

    def test_server_ignoring_ranges_falls_back_to_verified_serial_download(self):
        self.mode = "ignore_ranges"
        self.download()
        self.assertEqual(self.target.read_bytes(), self.payload)

    def test_wrong_content_range_never_publishes(self):
        self.mode = "wrong_range"

        with self.assertRaises(ValueError):
            self.download()

        self.assertFalse(self.target.exists())

    def test_whole_file_checksum_rejects_same_length_corruption(self):
        self.mode = "corrupt"

        with self.assertRaisesRegex(ValueError, "checksum"):
            self.download()

        self.assertFalse(self.target.exists())
        self.assertFalse(Path(str(self.target) + ".ranges").exists())





if __name__ == "__main__":
    unittest.main()
