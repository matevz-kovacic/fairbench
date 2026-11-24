"""
Unit: exomiser.dataset_processing.test_processing
Layer: Tests
Purpose: Verify sequential processing, durable evidence and safe cleanup.
Contract: Real storage in temporary directories, substituted native workers.
          Cover failure retention, original-exception preservation, containment
          and interrupted workspace allocation. No network or datasets.
"""

import json
import hashlib
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from . import acquisition, process, storage
from .. import dataset_inspection, dataset_normalization
from common import http


class ProcessingTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.engine = {"selection": {"version": "15.1.0"}}
        self.interval = {"id": "hg38_2024-02-29", "genome": {}, "phenotype": {}}

    def test_success_saves_reports_before_removing_each_interval(self):
        seen = []
        workspaces = []

        def acquire(interval, engine, workspace):
            # A repeated input must still be iterated; the coordinator owns no deduplication policy.
            self.assertFalse(list((self.root / "work").glob("*/dataset.bin")))
            self.assertIs(interval, self.interval)
            workspaces.append(workspace)
            seen.append("acquire")
            (workspace["work"] / "dataset.bin").write_bytes(b"historical data")

            return {"artifacts": ["original"]}

        def normalize(original, engine, workspace):
            self.assertEqual(original, {"artifacts": ["original"]})
            self.assertIs(engine, self.engine)
            seen.append("normalize")

            return {"artifacts": ["normalized"]}

        def inspect(original, normalized, engine, workspace):
            self.assertTrue((workspace["work"] / "dataset.bin").is_file())
            self.assertEqual(normalized, {"artifacts": ["normalized"]})
            seen.append("inspect")
            (workspace["reports"] / "native.log").write_text("checked", encoding="utf-8")

            return {"checks": ["test semantic inspection", "test engine inspection"]}

        with (
            patch.object(acquisition, "acquire", side_effect=acquire),
            patch.object(dataset_normalization, "normalize", side_effect=normalize),
            patch.object(dataset_inspection, "inspect", side_effect=inspect),
        ):
            process([self.interval, self.interval], self.engine, self.root, deep_inspection=True)

        self.assertEqual(seen, ["acquire", "normalize", "inspect"] * 2)
        self.assertEqual(len(workspaces), 2)

        for workspace in workspaces:
            self.assertFalse(workspace["work"].exists())
            self.assertTrue((workspace["reports"] / "native.log").is_file())
            report = json.loads((workspace["reports"] / "report.json").read_text())
            self.assertEqual(report["status"], "inspection_passed")
            self.assertEqual(report["interval"], self.interval)
            self.assertEqual(json.loads((workspace["reports"] / "normalization.json").read_text()),
                             {"artifacts": ["normalized"]})

    def test_inspection_failure_cleans_data_and_stops_before_next_interval(self):
        error = ValueError("semantic disagreement")
        saved = []

        def acquire(interval, engine, workspace):
            saved.append(workspace)
            (workspace["work"] / "dataset.bin").write_bytes(b"retain this")

            return {"artifacts": []}

        with (
            patch.object(acquisition, "acquire", side_effect=acquire) as download,
            patch.object(dataset_normalization, "normalize", return_value={"artifacts": []}),
            patch.object(dataset_inspection, "inspect", side_effect=error),
        ):
            with self.assertRaises(ValueError) as caught:
                process([self.interval, self.interval], self.engine, self.root, deep_inspection=True)

        self.assertIs(caught.exception, error)
        download.assert_called_once()
        self.assertFalse(saved[0]["work"].exists())
        self.assertTrue((saved[0]["reports"] / "failure.json").exists())
        self.assertFalse((saved[0]["reports"] / "report.json").exists())

    def test_measurement_runs_after_inspection_and_its_failure_cleans_everything(self):
        error = RuntimeError("measurement failed")
        events = []

        def consume(normalized, inspection, workspace):
            self.assertEqual(events, ["inspected"])
            self.assertTrue(workspace["work"].is_dir())
            raise error

        with (patch.object(acquisition, "acquire", return_value={"artifacts": []}),
              patch.object(dataset_normalization, "normalize", return_value={"artifacts": []}),
              patch.object(dataset_inspection, "inspect", side_effect=lambda *args: events.append("inspected") or {})):
            with self.assertRaises(RuntimeError) as caught:
                process([self.interval], self.engine, self.root, consume=consume, retain_reports=False, deep_inspection=True)

        self.assertIs(caught.exception, error)
        self.assertFalse(list((self.root / "work").iterdir()))
        self.assertFalse(list((self.root / "reports").iterdir()))

    def test_report_failure_still_cleans_working_data(self):
        with (
            patch.object(acquisition, "acquire", return_value={"artifacts": []}),
            patch.object(dataset_normalization, "normalize", return_value={"artifacts": []}),
            patch.object(dataset_inspection, "inspect", return_value={"not_json": object()}),
        ):
            with self.assertRaises(ValueError):
                process([self.interval], self.engine, self.root, deep_inspection=True)

        self.assertEqual(len(list((self.root / "work").iterdir())), 0)
        self.assertEqual(len(list((self.root / "reports").glob("*/failure.json"))), 1)

    def test_routine_processing_skips_inspection_and_cleans_after_consumption(self):
        for fail in (False, True):
            with self.subTest(fail=fail):
                workspaces = []

                def consume(normalized, inspection, workspace):
                    workspaces.append(workspace)
                    self.assertEqual(inspection["status"], "not_run")
                    self.assertTrue(workspace["work"].exists())

                    if fail:
                        raise RuntimeError("consumer failed")

                with (patch.object(acquisition, "acquire", return_value={"artifacts": []}),
                      patch.object(dataset_normalization, "normalize", return_value={"artifacts": []}),
                      patch.object(dataset_inspection, "inspect", side_effect=AssertionError("unexpected rescan")) as inspect):
                    if fail:
                        with self.assertRaisesRegex(RuntimeError, "consumer failed"):
                            process([self.interval], self.engine, self.root, consume=consume)

                    else:
                        process([self.interval], self.engine, self.root, consume=consume)

                inspect.assert_not_called()
                self.assertFalse(workspaces[0]["work"].exists())

                if not fail:
                    report = json.loads((workspaces[0]["reports"] / "report.json").read_text())
                    self.assertEqual(report["status"], "normalization_passed")
                    self.assertEqual(report["inspection"]["status"], "not_run")

    def test_diagnostic_write_failure_preserves_the_original_error(self):
        error = ValueError("original failure")
        write = storage._write_json

        def write_with_diagnostic_failure(path, value):
            if path.name == "failure.json":
                raise OSError("disk full")

            return write(path, value)

        with (
            patch.object(acquisition, "acquire", side_effect=error),
            patch.object(storage, "_write_json", side_effect=write_with_diagnostic_failure),
        ):
            with self.assertRaises(ValueError) as caught:
                process([self.interval], self.engine, self.root)

        self.assertIs(caught.exception, error)
        self.assertIn("disk full", error.__notes__[0])
        self.assertEqual(len(list((self.root / "work").iterdir())), 0)

    def test_cleanup_also_removes_an_unsuccessful_owned_workspace(self):
        workspace = storage.prepare_workspace(self.root, self.interval)
        storage.remove_workspace(workspace)
        self.assertFalse(workspace["work"].exists())

    def test_failed_owner_publication_cleans_partial_allocation(self):
        with patch.object(storage, "_write_json", side_effect=ValueError("owner write failed")):
            with self.assertRaisesRegex(ValueError, "owner write failed"):
                storage.prepare_workspace(self.root, self.interval)

        self.assertFalse(list((self.root / "work").iterdir()))

    def test_keyboard_interrupt_still_cleans(self):
        with patch.object(acquisition, "acquire", side_effect=KeyboardInterrupt):
            with self.assertRaises(KeyboardInterrupt):
                process([self.interval], self.engine, self.root)

        self.assertFalse(list((self.root / "work").iterdir()))
        self.assertEqual(len(list((self.root / "reports").glob("*/failure.json"))), 1)

    def test_failed_download_survives_workspace_cleanup_and_resumes_next_attempt(self):
        payload = b"verified archive bytes"
        checksum = hashlib.sha256(payload).hexdigest()
        component = {"release": "1711", "component": "hg38", "sha256": checksum,
                     "download_urls": ["https://example.org/1711_hg38.zip"]}
        interval = self.interval | {"genome": component, "phenotype": component}
        starts = []

        def acquire(interval, engine, workspace):
            return acquisition._archive(component, engine, workspace)

        def transfer(request, offset):
            starts.append(offset)
            target = request["destination"]
            partial = target.with_name(target.name + ".tmp")

            if len(starts) == 1:
                partial.write_bytes(payload[:8])

                return subprocess.CompletedProcess([], 28, b"", b"stalled"), {"http_code": 200}

            partial.write_bytes(partial.read_bytes() + payload[offset:])
            target.with_name(target.name + ".headers.tmp").write_text("HTTP/1.1 206 Partial Content\r\n")

            return subprocess.CompletedProcess([], 0, b"", b""), {"http_code": 206}

        with (patch.object(http, "_invoke_curl", side_effect=transfer), patch.object(http, "_RETRIES", 0),
              patch.object(acquisition, "acquire", side_effect=acquire),
              patch.object(dataset_normalization, "normalize", return_value={}),
              patch.object(dataset_inspection, "inspect", return_value={})):
            with self.assertRaises(ValueError):
                process([interval], self.engine, self.root, retain_reports=False)

            self.assertFalse(list((self.root / "work").iterdir()))
            self.assertEqual(len(list((self.root / "downloads").rglob("*.zip.tmp"))), 1)
            process([interval], self.engine, self.root, retain_reports=False)

        self.assertEqual(starts, [0, 8])
        self.assertFalse(list((self.root / "downloads").iterdir()))
        self.assertFalse(list((self.root / "work").iterdir()))

    def test_archive_cache_keeps_pending_resources_and_never_deletes_borrowed_sources(self):
        directory = self.root / "downloads"
        pending_url, finished_url = "https://example.org/pending.zip", "https://example.org/finished.zip"

        for url in (pending_url, finished_url):
            target = directory / acquisition._key(url)
            target.mkdir(parents=True)
            (target / "archive.zip").write_bytes(b"archive")

        borrowed = self.root / "borrowed.zip"
        borrowed.write_bytes(b"external archive")
        component = {"download_urls": [pending_url]}
        acquisition.release_unused(directory, [{"genome": component, "phenotype": component}])
        self.assertTrue((directory / acquisition._key(pending_url)).exists())
        self.assertFalse((directory / acquisition._key(finished_url)).exists())
        self.assertEqual(borrowed.read_bytes(), b"external archive")

    def test_cleanup_refuses_a_path_outside_the_owned_work_directory(self):
        workspace = storage.prepare_workspace(self.root, self.interval)
        storage.save_report(workspace, self.interval, self.engine, {"checks": []})
        unrelated = self.root / "keep"
        unrelated.mkdir()
        (unrelated / "important.txt").write_text("keep", encoding="utf-8")

        with self.assertRaises(ValueError):
            storage.remove_workspace(workspace | {"work": unrelated})

        self.assertTrue((unrelated / "important.txt").is_file())
        self.assertTrue(workspace["work"].is_dir())

    def test_cleanup_refuses_a_changed_owner_marker(self):
        workspace = storage.prepare_workspace(self.root, self.interval)
        (workspace["work"] / "owner.json").write_text('{}', encoding="utf-8")

        with self.assertRaises(ValueError):
            storage.remove_workspace(workspace)

        self.assertTrue(workspace["work"].is_dir())

    def test_cleanup_failure_does_not_hide_the_primary_failure(self):
        error = ValueError("inspection failed")

        with patch.object(acquisition, "acquire", side_effect=error), patch.object(storage, "remove_workspace", side_effect=OSError("cleanup failed")):
            with self.assertRaises(ValueError) as caught:
                process([self.interval], self.engine, self.root)

        self.assertIs(caught.exception, error)
        self.assertIn("cleanup failed", error.__notes__[0])
