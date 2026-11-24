"""Network outages must not discard verified chunks or publish unchecked bytes."""

import errno
from email.message import Message
import hashlib
import io
from pathlib import Path
from queue import SimpleQueue
import re
import socket
import ssl
import tempfile
from threading import Event
import unittest
from unittest.mock import Mock, patch
import urllib.error

from common import files
from . import dataset_intervals, network, transfers


class ImmediateEvent(Event):
    def wait(self, timeout=None):
        return self.is_set()


def dns_failure():
    return urllib.error.URLError(socket.gaierror(socket.EAI_NONAME, "Name or service not known"))


class RecoveryTest(unittest.TestCase):
    def test_progress_resets_the_outage_but_a_new_stall_is_still_bounded(self):
        recovery = network.Recovery(seconds=10)

        with patch.object(network.time, "monotonic", side_effect=[0, 9, 100, 110]):
            self.assertEqual(recovery.delay(TimeoutError()), 1)
            self.assertEqual(recovery.delay(TimeoutError()), 1)
            recovery.progress()
            self.assertEqual(recovery.delay(TimeoutError()), 1)

            with self.assertRaisesRegex(RuntimeError, "without payload progress"):
                recovery.delay(TimeoutError())

    def test_recovery_is_bounded_by_elapsed_time_not_four_fast_attempts(self):
        recovery = network.Recovery()

        with patch.object(network.time, "monotonic", side_effect=[0, 20, 1799, 1800]):
            self.assertEqual(recovery.delay(dns_failure()), 1)
            self.assertEqual(recovery.delay(dns_failure()), 2)
            self.assertEqual(recovery.delay(dns_failure()), 1)

            with self.assertRaisesRegex(RuntimeError, "chunks are retained"):
                recovery.delay(dns_failure())

    def test_retry_after_is_honoured_within_recovery_budget(self):
        error = urllib.error.HTTPError("https://example.org", 429, "rate limited", {"Retry-After": "120"}, None)
        self.assertEqual(network.Recovery().delay(error), 120)

    def test_certificate_and_disk_errors_are_not_retried(self):
        for error in (urllib.error.URLError(ssl.SSLCertVerificationError("invalid certificate")),
                      OSError(errno.ENOSPC, "No space left"), PermissionError("read only")):
            with self.subTest(error=type(error).__name__):
                self.assertFalse(network.retryable(error))

    def test_alias_is_limited_to_monarch_public_exomiser_paths(self):
        url = "https://data.monarchinitiative.org/exomiser/data/1902_hg19.zip"
        self.assertEqual(network.urls(url), [url, "https://storage.googleapis.com/data-public-monarchinitiative/exomiser/data/1902_hg19.zip"])

        for url in ("https://example.org/archive", "https://data.monarchinitiative.org/other/data.zip",
                    "https://data.monarchinitiative.org.attacker.invalid/exomiser/data/file.zip",
                    "https://data.monarchinitiative.org/exomiser/data/file.zip?token=private"):
            self.assertEqual(network.urls(url), [url])


class TransferRecoveryTest(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.payload = b"a complete artifact across multiple blocks"
        self.specification = {"url": "https://example.org/archive", "sha256": hashlib.sha256(self.payload).hexdigest(),
                              "md5": hashlib.md5(self.payload).hexdigest(), "bytes": len(self.payload)}
        self.target = self.root / "archive.zip"
        self.addCleanup(patch.stopall)
        patch.object(transfers, "Event", ImmediateEvent).start()

    def response(self, request, **options):
        start, end = map(int, re.fullmatch(r"bytes=(\d+)-(\d+)", request.headers["Range"]).groups())
        response = io.BytesIO(self.payload[start:end + 1])
        response.status = 206
        response.headers = {"Content-Range": f"bytes {start}-{end}/{len(self.payload)}"}

        return response

    def test_five_dns_failures_then_recovery_publishes_verified_artifact(self):
        calls = []

        def get(request, **options):
            calls.append(request.full_url)

            if len(calls) <= 5:
                raise dns_failure()

            return self.response(request, **options)

        with patch.object(transfers.urllib.request, "urlopen", side_effect=get):
            transfers.obtain(self.specification, self.target)

        self.assertEqual(len(calls), 6)
        self.assertEqual(self.target.read_bytes(), self.payload)
        self.assertFalse(list(self.root.rglob("*.tmp")))

    def test_dns_failure_uses_official_alias_and_records_transport(self):
        original = "https://data.monarchinitiative.org/exomiser/data/1902_hg19.zip"
        specification = {**self.specification, "url": original}
        alias = network.urls(original)[1]

        def get(request, **options):
            if request.full_url == original:
                raise dns_failure()

            self.assertEqual(request.full_url, alias)

            return self.response(request, **options)

        with patch.object(transfers.urllib.request, "urlopen", side_effect=get):
            transfers.obtain(specification, self.target)

        receipt = files.read_json(self.target.with_name("archive.zip.download.json"))
        self.assertEqual(receipt["source_url"], original)
        self.assertEqual(receipt["transfer_urls"], [alias])
        self.assertEqual(receipt["sha256"], specification["sha256"])

    def test_retry_exhaustion_preserves_completed_parts_and_next_call_reuses_them(self):
        parts = self.target.with_name("archive.zip.parts")
        parts.mkdir()

        with patch.object(transfers, "BLOCK_BYTES", 8):
            with patch.object(transfers.urllib.request, "urlopen", side_effect=self.response):
                transfers._part(self.specification, parts, 0, Event(), SimpleQueue())

            with patch.object(transfers, "OUTAGE_SECONDS", 0), \
                 patch.object(transfers.urllib.request, "urlopen", side_effect=dns_failure()):
                with self.assertRaisesRegex(RuntimeError, "recovery exhausted"):
                    transfers.obtain(self.specification, self.target)

            self.assertFalse(self.target.exists())
            self.assertEqual((parts / "00000.part").read_bytes(), self.payload[:8])
            self.assertFalse(list(parts.glob("*.tmp")))

            with patch.object(transfers.urllib.request, "urlopen", side_effect=self.response) as get:
                transfers.obtain(self.specification, self.target)

            self.assertTrue(all(call.args[0].headers["Range"] != "bytes=0-7" for call in get.call_args_list))

        self.assertEqual(self.target.read_bytes(), self.payload)
        self.assertFalse(parts.exists())

    def test_permanent_http_failure_is_not_retried(self):
        error = urllib.error.HTTPError(self.specification["url"], 404, "not found", {}, None)

        with patch.object(transfers.urllib.request, "urlopen", side_effect=error) as get:
            with self.assertRaises(urllib.error.HTTPError):
                transfers.obtain(self.specification, self.target)

        self.assertEqual(get.call_count, 1)
        self.assertFalse(self.target.exists())

    def test_missing_optional_alias_does_not_abort_recovery_of_primary(self):
        original = "https://data.monarchinitiative.org/exomiser/data/1902_hg19.zip"
        calls = []

        def get(request, **options):
            calls.append(request.full_url)

            if len(calls) == 1:
                raise dns_failure()

            if request.full_url != original:
                raise urllib.error.HTTPError(request.full_url, 404, "not found", {}, None)

            return self.response(request, **options)

        with patch.object(transfers.urllib.request, "urlopen", side_effect=get):
            transfers.obtain({**self.specification, "url": original}, self.target)

        self.assertEqual(calls, [original, network.urls(original)[1], original])
        self.assertEqual(self.target.read_bytes(), self.payload)

    def test_local_storage_failure_is_not_retried(self):
        with patch.object(transfers, "_receive", side_effect=OSError(errno.ENOSPC, "No space left")) as receive:
            with self.assertRaises(OSError):
                transfers.obtain(self.specification, self.target)

        self.assertEqual(receive.call_count, 1)
        self.assertFalse(self.target.exists())
        self.assertFalse(list(self.root.rglob("*.tmp")))

    def test_cancelled_backoff_releases_partial_file(self):
        stop = Event()
        stop.wait = lambda delay: stop.set()
        parts = self.root / "parts"
        parts.mkdir()

        with patch.object(transfers.urllib.request, "urlopen", side_effect=dns_failure()):
            with self.assertRaises(transfers.CancelledError):
                transfers._part(self.specification, parts, 0, stop, SimpleQueue())

        self.assertFalse(list(parts.iterdir()))

    def test_recovery_progress_is_published_by_coordinator_with_completed_count(self):
        events = SimpleQueue()
        events.put("DNS unavailable; retry in 60s")
        reporter = Mock()
        transfers._progress(reporter, "archive.zip", 41, 553, events, changed=False)
        state = reporter.update.call_args.kwargs
        self.assertIn("DNS unavailable", state["stage"])
        self.assertEqual((state["completed"], state["total"]), (41, 553))

    def test_fallback_does_not_weaken_whole_file_checksum(self):
        original = "https://data.monarchinitiative.org/exomiser/data/1902_hg19.zip"

        def get(request, **options):
            if request.full_url == original:
                raise dns_failure()

            return self.response(request, **options)

        with patch.object(transfers.urllib.request, "urlopen", side_effect=get):
            with self.assertRaisesRegex(ValueError, "checksum"):
                transfers.obtain({**self.specification, "url": original, "md5": "0" * 32}, self.target)

        self.assertEqual(list(self.root.iterdir()), [])

    def interrupted(self, request, take=3, *, timeout=True):
        response = self.response(request)
        original = response.read
        delivered = False

        def read(count):
            nonlocal delivered
            if delivered:
                if timeout:
                    raise TimeoutError("simulated stalled connection")
                return b""
            delivered = True
            return original(min(take, count))

        response.read = read
        return response

    def test_timeout_resumes_after_the_accepted_prefix(self):
        for timeout in (True, False):
            calls = []

            def get(request, **options):
                calls.append(request.headers["Range"])
                return self.interrupted(request, timeout=timeout) if len(calls) == 1 else self.response(request)

            with self.subTest(timeout=timeout), patch.object(transfers.urllib.request, "urlopen", side_effect=get):
                destination = self.root / str(timeout)
                transfers.obtain(self.specification, destination)

            self.assertEqual(destination.read_bytes(), self.payload)
            self.assertEqual(calls, [f"bytes=0-{len(self.payload)-1}", f"bytes=3-{len(self.payload)-1}"])
            self.assertFalse(list(self.root.rglob("*.tmp")))

    def test_each_request_is_bounded_but_existing_part_layout_is_unchanged(self):
        with patch.object(transfers, "REQUEST_BYTES", 8), \
             patch.object(transfers.urllib.request, "urlopen", side_effect=self.response) as get:
            transfers.obtain(self.specification, self.target)

        ranges = [tuple(map(int, re.fullmatch(r"bytes=(\d+)-(\d+)", call.args[0].headers["Range"]).groups()))
                  for call in get.call_args_list]
        self.assertTrue(all(end-start+1 <= 8 for start,end in ranges))
        self.assertEqual(sum(end-start+1 for start,end in ranges), len(self.payload))
        self.assertEqual(files.read_json(self.target.with_name("archive.zip.download.json"))["ranges"], 1)
        self.assertEqual(self.target.read_bytes(), self.payload)

    def test_progress_keeps_a_slow_transfer_alive_beyond_an_old_failure_deadline(self):
        def get(request, **options):
            start,end = map(int,re.fullmatch(r"bytes=(\d+)-(\d+)",request.headers["Range"]).groups())
            return self.interrupted(request) if end-start+1 > 3 else self.response(request)

        with patch.object(transfers, "OUTAGE_SECONDS", 5), \
             patch.object(network.time, "monotonic", side_effect=iter(range(0, 100000, 1000))), \
             patch.object(transfers.urllib.request, "urlopen", side_effect=get):
            transfers.obtain(self.specification, self.target)

        self.assertEqual(self.target.read_bytes(), self.payload)

    def test_resumed_range_must_have_the_requested_offset(self):
        calls = []

        def get(request, **options):
            calls.append(request)
            if len(calls) == 1:
                return self.interrupted(request)
            response = self.response(request)
            response.headers["Content-Range"] = f"bytes 0-{len(self.payload)-1}/{len(self.payload)}"
            return response

        with patch.object(transfers.urllib.request, "urlopen", side_effect=get):
            with self.assertRaisesRegex(ValueError, "exact requested byte range"):
                transfers.obtain(self.specification, self.target)

        self.assertFalse(self.target.exists())
        self.assertFalse(list(self.root.rglob("*.tmp")))

    def test_resumed_corrupt_suffix_still_fails_the_whole_entity_checksum(self):
        calls = []

        def get(request, **options):
            calls.append(request)
            if len(calls) == 1:
                return self.interrupted(request)
            response = self.response(request)
            response.getbuffer()[0] ^= 1
            return response

        with patch.object(transfers.urllib.request, "urlopen", side_effect=get):
            with self.assertRaisesRegex(ValueError, "checksum"):
                transfers.obtain(self.specification, self.target)

        self.assertEqual(list(self.root.iterdir()), [])

    def test_transport_receipt_lists_endpoints_that_contributed_prefix_and_suffix(self):
        original = "https://data.monarchinitiative.org/exomiser/data/1811_hg19.zip"
        alias = network.urls(original)[1]

        def get(request, **options):
            return self.interrupted(request) if request.full_url == original else self.response(request)

        with patch.object(transfers.urllib.request, "urlopen", side_effect=get):
            transfers.obtain({**self.specification, "url": original}, self.target)

        self.assertEqual(files.read_json(self.target.with_name("archive.zip.download.json"))["transfer_urls"], [original, alias])
        self.assertEqual(self.target.read_bytes(), self.payload)

    def test_failed_ranges_reduce_request_size(self):
        calls = []

        def get(request, **options):
            calls.append(request.headers["Range"])
            if len(calls) == 1:
                raise TimeoutError()
            return self.response(request)

        with patch.object(transfers, "REQUEST_BYTES", 16), patch.object(transfers, "MIN_REQUEST_BYTES", 4), \
             patch.object(transfers.urllib.request, "urlopen", side_effect=get):
            transfers.obtain(self.specification, self.target)

        self.assertEqual(calls[:2], ["bytes=0-15", "bytes=0-7"])
        self.assertEqual(self.target.read_bytes(), self.payload)


class ProbeRecoveryTest(unittest.TestCase):
    def response(self):
        response = io.BytesIO()
        response.status = 200
        response.headers = Message()
        response.headers['Content-Length'] = '9'

        return response

    def test_probe_records_original_identity_and_actual_response_source(self):
        url = "https://data.monarchinitiative.org/exomiser/data/1902_hg19.zip"
        specification = {"url": url, "available_by": "2019-03-13"}

        with patch.object(dataset_intervals.urllib.request, "urlopen", side_effect=[dns_failure(), self.response()]):
            result = dataset_intervals.probe(specification, retry=True)

        self.assertTrue(result['accessible'])
        self.assertEqual(result['url'], url)
        self.assertEqual(result['response_url'], network.urls(url)[1])
        self.assertEqual(result['available_by'], '2019-03-13')
        self.assertEqual(len(result['probe_errors']), 1)

    def test_required_probe_recovers_and_displays_waiting_status(self):
        reporter = Mock()

        with patch.object(dataset_intervals.urllib.request, "urlopen", side_effect=[dns_failure()] * 5 + [self.response()]), \
             patch.object(dataset_intervals.time, "sleep") as sleep:
            result = dataset_intervals.probe({'url':'https://example.org/archive'}, retry=True, reporter=reporter)

        self.assertTrue(result['accessible'])
        self.assertEqual(sleep.call_count, 5)
        self.assertTrue(any('DNS unavailable' in call.kwargs['stage'] for call in reporter.update.call_args_list))

    def test_optional_accessibility_probe_does_not_wait(self):
        with patch.object(dataset_intervals.urllib.request, "urlopen", side_effect=dns_failure()), \
             patch.object(dataset_intervals.time, "sleep") as sleep:
            result = dataset_intervals.probe({'url':'https://example.org/archive'})

        self.assertFalse(result['accessible'])
        sleep.assert_not_called()


if __name__ == '__main__':
    unittest.main()
