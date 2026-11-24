"""Status writing must never prevent deletion of a batch attempt's outputs."""

import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from . import inspect_downloaded as batch
from .adapters import files
from .dataset_processing import storage


class BatchCleanupTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.workspace = storage.prepare_workspace(self.root / "attempts", {"id": "test"})
        (self.workspace["work"] / "dataset").write_bytes(b"disposable dataset")
        (self.workspace["reports"] / "native-output.jsonl").write_text("disposable output")
        self.result = {"job": {"id": "test", "kind": "interval"}, "status": "failed"}

    def assert_removed(self):
        self.assertFalse(self.workspace["work"].exists())
        self.assertFalse(self.workspace["reports"].exists())

    def test_unreadable_diagnostics_cannot_prevent_cleanup(self):
        with patch.object(batch, "_inspection_status", side_effect=OSError("status unreadable")):
            batch._finish_job(self.root, self.workspace, self.result, ValueError("failed"), time.monotonic())
        self.assert_removed()
        status = files.read_json(self.root / "results/test.json")
        self.assertEqual(status["status"], "failed")
        self.assertEqual(status["status_error"], "status unreadable")
        self.assertTrue(status["work_removed"] and status["outputs_removed"])

    def test_status_publication_failure_still_removes_data_and_outputs(self):
        with patch.object(batch.files, "write_json", side_effect=OSError("status destination locked")):
            with self.assertRaisesRegex(OSError, "status destination locked"):
                batch._finish_job(self.root, self.workspace, self.result, ValueError("failed"), time.monotonic())
        self.assert_removed()

    def test_a_failed_acquisition_does_not_claim_normalization_was_tested(self):
        files.write_json(self.workspace["reports"] / "phase.json", {"phase": "acquisition"})
        status = batch._inspection_status(self.workspace, self.result)
        self.assertEqual(set(status.values()), {"not_run"})

    def test_native_failure_preserves_successful_content_status(self):
        files.write_json(self.workspace["reports"] / "phase.json", {"phase": "deep_inspection"})
        for name in ("normalization.json", "semantic-inspection.json"):
            files.write_json(self.workspace["reports"] / name, {})
        self.assertEqual(batch._inspection_status(self.workspace, self.result), {
            "normalization": "passed", "semantic_inspection": "passed", "native_integration": "failed",
        })

    def test_summary_keeps_content_success_separate_and_detects_an_orphaned_workspace(self):
        job = {"id": "pair", "kind": "interval", "keys": ["hg38:test", "phenotype:test"]}
        files.write_json(self.root / "inventory.json", {
            "archives": {key: {"path": key + ".zip"} for key in job["keys"]}, "jobs": [job],
        })
        files.write_json(self.root / "results/pair.json", {
            "job": job, "status": "failed", "normalization": "passed", "semantic_inspection": "passed",
            "native_integration": "failed", "work_removed": True, "outputs_removed": True,
        })
        report = batch._summarize(self.root, "finished_with_failures")
        self.assertEqual(report["passed_archives"], 2)
        self.assertEqual(report["native_intervals_passed"], 0)
        self.assertEqual({row["status"] for row in report["archives"].values()}, {"semantics_passed"})
        self.assertFalse(report["all_work_removed"])
        self.assertFalse(report["all_outputs_removed"])
