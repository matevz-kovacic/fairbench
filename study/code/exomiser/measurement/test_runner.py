"""Failure status, truth separation and restart at the measurement boundary."""

import json
import sqlite3
import tempfile
import unittest
from contextlib import closing
from datetime import date
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from common import files
from . import batch, catalogue, patients, run, storage, dataset_processing
from patients.novelty.classification import classify


class MeasurementRunnerTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.patient = {"patient_id": "p", "assembly": "hg38", "exclusion": "", "truth": {"entrez_id": "1"},
                        "diseases": [], "novelty": classify({"diseases": []}, {}),
                        "publication": {"date": "2020-02-01", "lower": "2020-02-01", "upper": "2020-02-01"}}
        self.interval = {"id": "dataset", "assembly": "hg38", "start_inclusive": "2020-01-01"}
        self.input = SimpleNamespace(sha256="a"*64,assembly="hg38",vcf=self.root/"input.vcf",sex="MALE",hpo_ids=())
        self.workspaces = []
        self.resources = {"common": SimpleNamespace(patients=object(), inputs=object()), "datasets": {"intervals": [self.interval], "directory": self.root / "datasets"},
                          "engine": {"runtime": {"root": self.root}}}
        self.context = [patch.object(catalogue, "read", return_value=[self.patient]),
                        patch.object(patients, "read_input", return_value=self.input),
                        patch("exomiser.measurement._provenance", return_value={}),
                        patch("exomiser.measurement.parallel.WORKERS", 1),
                        patch("exomiser.measurement.java.classpath", return_value="fixture"),
                        patch("exomiser.measurement.variant_audit.capture", return_value={"p": {}})]

        for context in self.context:
            context.start()
            self.addCleanup(context.stop)

    def consume(self, intervals, engine, directory, *, consume, retain_reports, download_directory, retain_downloads, deep_inspection):
        self.assertTrue(deep_inspection)
        self.assertFalse(retain_reports)
        self.assertFalse(directory.is_relative_to(self.root / "results"))
        self.workspaces.append(directory)
        reports = directory / "reports"
        files.write_json(reports / "acquisition.json", {"archives": [{"sha256": "a" * 64}]})
        consume({"operation": "fixture_conversion", "artifacts": [{"role": role, "files": [{"path": "fixture"}]} for role in ("variants", "clinvar")]}, {"status": "not_run"}, {"work": directory, "reports": reports})

    def test_failed_run_is_distinct_from_missing_gene_and_retry_recovers(self):
        with (patch.object(dataset_processing, "process", side_effect=self.consume),
              patch.object(batch, "run", side_effect=batch.NativeBatchError("engine failed"))):
            with self.assertRaisesRegex(batch.NativeBatchError, "engine failed"):
                run(self.resources, date(2020, 3, 1), self.root / "results")
        handle = storage.locate(self.root / "results")

        self.assertEqual(json.loads(handle.manifest.read_text())["failed_cells"], 1)

        with (patch.object(dataset_processing, "process", side_effect=self.consume),
              patch.object(batch, "run", side_effect=self.empty_batch) as execute):
            run(self.resources, date(2020, 3, 1), self.root / "results")

        self.assertEqual(execute.call_args.args[0], [self.input])
        self.assertEqual(len(self.workspaces), 2)
        self.assertTrue(all(not path.exists() for path in self.workspaces))

        with closing(sqlite3.connect(handle.database)) as connection:
            self.assertEqual(connection.execute("SELECT outcome,correct_gene_rank,candidate_count FROM results").fetchone(),
                             ("not_ranked", None, 0))
            status = json.loads(connection.execute("SELECT status FROM datasets").fetchone()[0])
            self.assertEqual(status["deep_inspection"], "not_run")
            self.assertTrue(status["temporary_data_removed"])
            self.assertEqual(status["acquisition"]["archives"][0]["sha256"], "a" * 64)
            self.assertEqual(status["conversion"]["operation"], "fixture_conversion")

        with patch.object(dataset_processing, "process", side_effect=AssertionError("completed cells must be skipped")):
            run(self.resources, date(2020, 3, 1), self.root / "results")

    def test_failed_dataset_status_survives_diagnostic_cleanup(self):
        with patch.object(dataset_processing, "process", side_effect=ValueError("inspection failed")):
            with self.assertRaisesRegex(ValueError, "inspection failed"):
                run(self.resources, date(2020, 3, 1), self.root / "results")

        with closing(sqlite3.connect(self.root / "results" / "results.sqlite")) as connection:
            status = json.loads(connection.execute("SELECT status FROM datasets").fetchone()[0])

        self.assertEqual(status["status"], "failed")
        self.assertEqual(status["error"], "inspection failed")

    def test_internal_rank_disagreement_aborts_without_a_retryable_cell(self):
        with (patch.object(dataset_processing, "process", side_effect=self.consume),
              patch.object(batch, "run", side_effect=self.empty_batch),
              patch("exomiser.measurement._verify_rank", side_effect=ValueError("rank disagrees"))):
            with self.assertRaisesRegex(ValueError, "rank disagrees"):
                run(self.resources, date(2020, 3, 1), self.root / "results")

        with closing(sqlite3.connect(self.root / "results/results.sqlite")) as connection:
            self.assertEqual(connection.execute("SELECT count(*) FROM results").fetchone()[0], 0)

        self.assertTrue(all(not path.exists() for path in self.workspaces))

    def empty_batch(self, inputs, normalized, engine, analysis, directory, consume, *, cancel=None):
        for index, patient in enumerate(inputs):
            consume(index, [], {})

    def test_missing_batch_callback_is_an_integrity_failure(self):
        with (patch.object(dataset_processing, "process", side_effect=self.consume),
              patch.object(batch, "run", return_value=None)):
            with self.assertRaisesRegex(ValueError, "did not deliver every"):
                run(self.resources, date(2020, 3, 1), self.root / "results")

    def test_summary_failure_does_not_replace_primary_error(self):
        original = ValueError("primary inspection failure")

        with (patch.object(dataset_processing, "process", side_effect=original),
              patch.object(storage, "finish", side_effect=OSError("summary unavailable"))):
            with self.assertRaises(ValueError) as caught:
                run(self.resources, date(2020, 3, 1), self.root / "results")

        self.assertIs(caught.exception, original)
        self.assertIn("summary unavailable", original.__notes__[0])
