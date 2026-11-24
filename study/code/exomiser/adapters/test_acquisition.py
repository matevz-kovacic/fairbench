"""
Unit: exomiser.adapters.test_acquisition
Layer: Tests
Purpose: Verify idempotent transfers, resumable partials and trusted local reuse.
Contract: Local HTTP server and temporary files only. Check published hashes,
          no repeat transfer, no incomplete publication and no mutation of raw files.
"""

import hashlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import subprocess
import tempfile
import threading
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

from common import downloads, files, http
from . import zipfiles


class DownloadTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.payload = b"complete and pinned resource\n" * 4096
        self.checksum = hashlib.sha256(self.payload).hexdigest()
        self.requests = []
        payload, requests = self.payload, self.requests

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):
                start = int(self.headers.get("Range", "bytes=0-").split("=")[1].split("-")[0])
                requests.append(start)
                self.send_response(206 if start else 200)
                self.send_header("Content-Length", str(len(payload) - start))

                if start:
                    self.send_header("Content-Range", f"bytes {start}-{len(payload)-1}/{len(payload)}")

                self.end_headers()
                self.wfile.write(payload[start:])

            def log_message(self, *args):
                pass

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)
        self.url = f"http://127.0.0.1:{self.server.server_port}/archive.zip"

    def test_complete_download_is_verified_and_reused_without_another_request(self):
        target = self.root / "archive.zip"
        http.download_file(self.url, target, expected_sha256=self.checksum)
        timestamp = target.stat().st_mtime_ns
        http.download_file(self.url, target, expected_sha256=self.checksum)
        self.assertEqual(self.requests, [0])
        self.assertEqual(target.read_bytes(), self.payload)
        self.assertEqual(target.stat().st_mtime_ns, timestamp)
        self.assertFalse(target.with_name(target.name + ".tmp").exists())

    def test_interrupted_pinned_download_resumes_without_publishing_a_partial(self):
        target = self.root / "archive.zip"
        offset = len(self.payload) // 2

        def interrupted(request, start):
            target.with_name(target.name + ".tmp").write_bytes(self.payload[:offset])

            return subprocess.CompletedProcess([], 18, b"", b"interrupted"), {"http_code": 200}

        with patch.object(http, "_invoke_curl", side_effect=interrupted), patch.object(http, "_RETRIES", 0):
            with self.assertRaises(ValueError):
                http.download_file(self.url, target, expected_sha256=self.checksum)

        self.assertFalse(target.exists())
        http.download_file(self.url, target, expected_sha256=self.checksum)
        self.assertEqual(self.requests, [offset])
        self.assertEqual(target.read_bytes(), self.payload)

    def test_corrupt_completed_download_is_refused_without_overwriting_it(self):
        target = self.root / "archive.zip"
        http.download_file(self.url, target, expected_sha256=self.checksum)
        target.write_bytes(b"changed")

        with self.assertRaises(ValueError):
            http.download_file(self.url, target, expected_sha256=self.checksum)

        self.assertEqual(self.requests, [0])
        self.assertEqual(target.read_bytes(), b"changed")

    def test_prior_download_without_receipt_can_be_verified_and_borrowed(self):
        target = self.root / "old-raw.zip"
        target.write_bytes(self.payload)
        stamp = target.stat().st_mtime_ns
        catalogue = {self.url: {"path": str(target), "sha256": self.checksum, "bytes": len(self.payload)}}

        for _ in range(2):
            self.assertEqual(downloads.borrowed(self.url, None, catalogue, self.root / "reports"), target)

        self.assertEqual(target.stat().st_mtime_ns, stamp)
        self.assertEqual(self.requests, [])
        self.assertTrue(list((self.root / "reports").glob("*.borrowed.json")))

    def test_wrong_prior_download_never_becomes_trusted(self):
        target = self.root / "old-raw.zip"
        target.write_bytes(b"untrusted")
        catalogue = {self.url: {"path": str(target), "sha256": self.checksum}}

        with self.assertRaises(ValueError):
            downloads.borrowed(self.url, None, catalogue, self.root / "reports")

        self.assertFalse((self.root / "reports").exists())


class ExtractionTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.archive = self.root / "input.zip"

    def test_completed_extraction_reuses_identical_files(self):
        with zipfile.ZipFile(self.archive, "w") as archive:
            archive.writestr("release/resource", b"all bytes")

        target = self.root / "extracted"
        first = zipfiles.extract(self.archive, target)
        stamp = (target / "release/resource").stat().st_mtime_ns
        self.assertEqual(first, zipfiles.extract(self.archive, target))
        self.assertEqual(stamp, (target / "release/resource").stat().st_mtime_ns)
        (target / "release/resource").write_bytes(b"changed")

        with self.assertRaises(ValueError):
            zipfiles.extract(self.archive, target)

    def test_verified_archive_is_not_rehashed_and_extraction_reports_progress(self):
        with zipfile.ZipFile(self.archive, "w") as archive:
            archive.writestr("resource", b"all bytes")

        owned = self.root / "download.zip"
        downloads.import_file("https://example.org/input.zip", self.archive, owned, files.digest(self.archive))
        events = []

        with patch.object(files, "digest", side_effect=AssertionError("verified archive was rehashed")):
            record = zipfiles.extract(owned, self.root / "extracted", progress=lambda *event: events.append(event))

        self.assertEqual(events, [("resource", 0, 9), ("resource", 9, 9)])
        self.assertEqual(record["files"]["resource"]["sha256"], hashlib.sha256(b"all bytes").hexdigest())

    def test_zip_crc_is_still_checked_for_a_verified_download(self):
        with zipfile.ZipFile(self.archive, "w") as archive:
            archive.writestr("resource", b"unique payload")

        self.archive.write_bytes(self.archive.read_bytes().replace(b"unique payload", b"broken payload"))
        owned = self.root / "download.zip"
        downloads.import_file("https://example.org/input.zip", self.archive, owned, files.digest(self.archive))

        with self.assertRaises(zipfile.BadZipFile):
            zipfiles.extract(owned, self.root / "extracted")

        self.assertFalse((self.root / "extracted").exists())

    def test_partial_extraction_is_not_a_completed_directory(self):
        with zipfile.ZipFile(self.archive, "w") as archive:
            archive.writestr("release/resource", b"all bytes")

        target = self.root / "extracted"
        partial = self.root / "extracted.tmp" / "release"
        partial.mkdir(parents=True)
        (partial / "resource.tmp").write_bytes(b"all")
        self.assertFalse(target.exists())
        zipfiles.extract(self.archive, target)
        self.assertEqual((target / "release/resource").read_bytes(), b"all bytes")
        self.assertTrue((target / "extraction.json").is_file())

    def test_archive_traversal_is_rejected(self):
        with zipfile.ZipFile(self.archive, "w") as archive:
            archive.writestr("../outside", b"bad")

        with self.assertRaises(ValueError):
            zipfiles.extract(self.archive, self.root / "extracted")

        self.assertFalse((self.root / "outside").exists())

    def test_extraction_cannot_reuse_a_different_member_selection(self):
        with zipfile.ZipFile(self.archive, "w") as archive:
            archive.writestr("one", b"first")
            archive.writestr("two", b"second")

        target = self.root / "extracted"
        zipfiles.extract(self.archive, target, ["one"])

        with self.assertRaises(ValueError):
            zipfiles.extract(self.archive, target, ["two"])

    def test_stale_unexpected_partial_file_is_not_published(self):
        with zipfile.ZipFile(self.archive, "w") as archive:
            archive.writestr("one", b"first")

        target = self.root / "extracted"
        partial = self.root / "extracted.tmp"
        partial.mkdir()
        (partial / "unrelated").write_text("keep")

        with self.assertRaises(ValueError):
            zipfiles.extract(self.archive, target)

        self.assertFalse(target.exists())
