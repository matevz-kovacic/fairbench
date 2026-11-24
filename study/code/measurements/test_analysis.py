"""Pairing, denominators and persistent exports under the shared tie rule."""

import csv
import tempfile
import unittest
from dataclasses import replace
from datetime import date
from pathlib import Path

from common import files
from . import analysis, storage
from .test_metrics import measurement
from .test_measurements import patient, intervals, planning


def later(record, identifier="c", date="2020-03-01"):
    return replace(record, dataset_id=identifier, dataset_date=date, dataset_index=2)


def failed(record):
    return replace(record, outcome="failed", correct_gene_rank=None, candidate_count=None,
                   higher_score_count=None, tied_score_count=None)


class PairedAnalysisTests(unittest.TestCase):
    def test_each_snapshot_uses_only_the_same_patient_baselines(self):
        baseline = measurement([1] * 10)
        records = [baseline, later(measurement([2, 1])), replace(measurement([1]), patient_id="baseline_only")]
        rows = analysis.summarize(records)
        row = next(row for row in rows if row["novelty_stratum"] == "all" and row["top_k"] == 1
                   and row["tie_policy"] == "fractional")
        self.assertEqual((row["paired_cases"], row["baseline_accuracy_percent"], row["later_accuracy_percent"]), (1, 10, 100))
        self.assertEqual(row["inflation_percentage_points"], 90)
        self.assertEqual(len(rows), 18)

    def test_missing_gene_is_scored_but_failed_or_missing_runs_are_not(self):
        baseline = measurement([1])
        records = [baseline, later(measurement([], "missing")),
                   replace(later(baseline), patient_id="no_baseline"),
                   replace(failed(baseline), patient_id="failed_baseline"),
                   replace(later(baseline), patient_id="failed_baseline"),
                   replace(failed(later(baseline)), patient_id="failed_later")]
        row = analysis.summarize(records)[0]
        self.assertEqual(row["paired_cases"], 1)
        self.assertEqual(row["baseline_missing_cases"], 1)
        self.assertEqual(row["baseline_failed_cases"], 1)
        self.assertEqual(row["later_failed_cases"], 1)
        self.assertEqual(row["inflation_percentage_points"], -100)

    def test_no_pairs_does_not_report_zero_accuracy(self):
        row = analysis.summarize([later(measurement([1]))])[0]
        self.assertEqual(row["paired_cases"], 0)
        self.assertIsNone(row["inflation_percentage_points"])
        self.assertIsNone(row["baseline_accuracy_percent"])

    def test_duplicate_or_incompatible_pairs_are_rejected(self):
        baseline = measurement([1])

        for records in ([baseline, baseline], [baseline, replace(baseline, dataset_id="other")],
                        [baseline, later(baseline, date="2019-01-01")],
                        [baseline, replace(later(baseline), patient_publication_date="2020-02-05")]):
            with self.assertRaises(ValueError):
                analysis.summarize(records)

    def test_save_export_and_verify_preserve_fractional_credits(self):
        with tempfile.TemporaryDirectory() as temporary:
            plan = planning.build([patient()], intervals(), date(2020, 3, 31))
            handle = storage.initialize(Path(temporary), plan, {}, snapshot_ids=["a", "c"])
            storage.save(handle, measurement([1] * 10), {})
            storage.save(handle, later(measurement([1])), {})
            storage.finish(handle)
            storage.verify_complete(handle)

            with handle.records.open(newline="") as stream:
                records = list(csv.DictReader(stream))

            self.assertEqual(records[0]["top1_credit"], "0.1")
            self.assertEqual(records[0]["tied_score_count"], "10")

            with (handle.directory / "accuracy.csv").open(newline="") as stream:
                rows = list(csv.DictReader(stream))

            row = next(row for row in rows if row["novelty_stratum"] == "all" and row["top_k"] == "1"
                       and row["tie_policy"] == "fractional")
            self.assertEqual(row["inflation_percentage_points"], "90.0")
            self.assertEqual(files.read_json(handle.manifest)["scoring_rule"], "fractional_ties_v1")
            (handle.directory / "accuracy.csv").write_text("changed")

            with self.assertRaisesRegex(ValueError, "accuracy export"):
                storage.verify_complete(handle)

    def test_old_scoring_schema_cannot_silently_resume(self):
        with tempfile.TemporaryDirectory() as temporary:
            plan = planning.build([patient()], intervals(), date(2020, 3, 31))
            handle = storage.initialize(Path(temporary), plan, {})
            manifest = files.read_json(handle.manifest)
            manifest["freeze"]["schema"] = 3
            files.write_json(handle.manifest, manifest)

            with self.assertRaisesRegex(ValueError, "frozen study"):
                storage.initialize(Path(temporary), plan, {})
