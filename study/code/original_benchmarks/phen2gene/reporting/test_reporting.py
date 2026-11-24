"""
Unit: original_benchmarks.phen2gene.reporting.test_reporting
Layer: Tests
Purpose: Verify paired arithmetic, publication clusters and durable report output.
Contract: Synthetic fixtures test analysis; they are never written as study results.
"""

import csv
import json
import tempfile
import unittest
import zipfile
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import numpy as np

from common import files

from ..measurement import summary
from ..models import Resource
from . import export, manuscript, run, statistics, tables


def fixture():
    state = {"id": "state", "available_before": "2016-01-01",
             "bundle": {"commit_date": "2016-01-01", "sha256": "a" * 64},
             "profiles": {"date": "2015-12-01", "sha256": "b" * 64}}
    jobs, records = [], []

    for index, (pmid, released, rebuilt, historical) in enumerate((("1", 1, 1, 20), ("1", 1, 1, 20),
                                                                ("2", 1, 1, 20), ("3", 20, 20, 1))):
        case = {"patient_id": "AJHG/p" + str(index), "group": "AJHG", "gene_symbol": "GENE", "pmid": pmid,
                "input_sha256": "c" * 64, "source_publication": {"lower": "2017-01-01", "upper": "2017-01-01"}}
        job = {"patient": case, "exclusion": None, "stratum": "unresolved", "state": state, "cutoff": "2017-01-01",
               "publication": case["source_publication"], "date_basis": "source_publication"}
        arms = {arm: {"paper_rank": rank, "truth_present": True} for arm, rank in zip(statistics.ARMS, (released, rebuilt, historical))}
        records.append({"patient_id": case["patient_id"], "group": "AJHG", "gene_symbol": "GENE", "exclusion": None,
                        "stratum": "unresolved", "software_test_only": False, "arms": arms,
                        "reference_check": {"same_entire_ranking": True, "maximum_normalized_score_difference": 0.0}})
        jobs.append(job)

    plan = {"jobs": jobs, "dry_run": False, "original_input_count": 4, "selected_count": 4, "eligible_pairs": 4}
    inputs = {"archive": {"expected_input_files": 4}, "truth_without_input": []}
    invocation = {"study_date": "2026-10-30", "catalogue": {"engine": {
        "release": "test", "scoring_commit": "fixture-scorer", "generator_commit": "fixture-generator"}}}

    return records, plan, inputs, invocation


class StatisticsTest(unittest.TestCase):
    def test_paired_counts_direction_and_control_are_correct(self):
        records, plan, _, _ = fixture()
        output = tables.create(records, plan)
        row = next(row for row in output["primary"] if row["comparison"] == "knowledge_timing" and row["top_k"] == 1)
        self.assertEqual((row["n"], row["publication_clusters"]), (4, 3))
        self.assertEqual((row["reference_successes"], row["comparator_successes"]), (3, 1))
        self.assertEqual((row["reference_only"], row["comparator_only"]), (3, 1))
        self.assertEqual(row["difference_pp"], 50)
        self.assertLess(row["difference_ci_low_pp"], 0)
        self.assertGreater(row["difference_ci_high_pp"], 0)
        control = next(row for row in output["primary"] if row["comparison"] == "reconstruction_control")
        self.assertEqual(control["difference_pp"], 0)
        self.assertIsNone(control["difference_ci_low_pp"])
        self.assertEqual(control["ci_status"], "degenerate_bootstrap")

    def test_clusters_are_resampled_as_whole_publications_with_patient_weights(self):
        records, plan, _, _ = fixture()
        jobs = {job["patient"]["patient_id"]: job for job in plan["jobs"]}
        _, samples, count, _ = statistics._estimates(records, jobs, False)
        possible = set()

        for a in range(4):
            for b in range(4 - a):
                c = 3 - a - b
                possible.add(round(100 * (2 * a + b - c) / (2 * a + b + c), 8))

        deltas = np.round(samples[:, 1, 0] - samples[:, 2, 0], 8)
        self.assertEqual(count, 3)
        self.assertEqual(set(deltas), possible)
        _, again, _, _ = statistics._estimates(list(reversed(records)), jobs, False)
        np.testing.assert_array_equal(samples, again)

    def test_exclusions_and_missing_truth_do_not_inflate_accuracy(self):
        records, plan, _, _ = fixture()
        records[0]["exclusion"] = plan["jobs"][0]["exclusion"] = "missing_date"
        records[0]["arms"] = {"released_reference": records[0]["arms"]["released_reference"]}
        records[1]["arms"]["historical"] = {"paper_rank": 1000, "truth_present": False}
        tables.validate(records, plan)
        output = tables.create(records, plan)
        row = next(row for row in output["primary"] if row["comparison"] == "knowledge_timing" and row["top_k"] == 1)
        self.assertEqual((row["n"], row["reference_successes"], row["comparator_successes"]), (3, 2, 1))
        self.assertEqual(output["replay"][0]["n"], 4)
        self.assertEqual(output["unresolved_strata"], 3)
        new_gene = next(row for row in output["comparisons"] if row["subset"] == "new_disease_gene")
        self.assertEqual(new_gene["n"], 0)
        self.assertIsNone(new_gene["difference_pp"])

    def test_missing_pairs_and_duplicates_cannot_be_published(self):
        records, plan, _, _ = fixture()

        with self.assertRaisesRegex(ValueError, "exactly one"):
            tables.validate(records[:-1], plan)

        with self.assertRaisesRegex(ValueError, "exactly one"):
            tables.validate(records + [records[0]], plan)

        del records[0]["arms"]["historical"]

        with self.assertRaisesRegex(ValueError, "Incomplete"):
            tables.validate(records, plan)

    def test_smoke_and_single_publication_have_no_inferential_intervals(self):
        records, plan, _, _ = fixture()
        jobs = {job["patient"]["patient_id"]: job for job in plan["jobs"]}
        rows = statistics.compare(records, jobs, software_test=True)
        self.assertTrue(all(row["difference_ci_low_pp"] is None for row in rows))
        self.assertEqual(rows[0]["ci_status"], "software_validation_only")
        rows = statistics.compare(records[:2], jobs)
        self.assertEqual(rows[0]["ci_status"], "fewer_than_two_publications")


class ExportTest(unittest.TestCase):
    def test_report_preserves_evidence_and_reconciles_machine_readable_outputs(self):
        records, plan, inputs, invocation = fixture()

        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            directory = root / "results"
            directory.mkdir()
            directory.joinpath("measurements.jsonl").write_text("\n".join(json.dumps(row) for row in records), encoding="utf-8")
            values = {"summary": summary.create(records, inputs, plan), "plan": plan, "patients": inputs,
                      "invocation": invocation, "datasets": {"states": []}}

            for name, value in values.items():
                files.write_json(directory / (name + ".json"), value)

            directory.joinpath("implementation.zip").write_bytes(b"fixture provenance")
            evidence = root / "patients/publication_evidence"
            evidence.mkdir(parents=True)
            evidence.joinpath("source.xml").write_text("<fixture/>", encoding="utf-8")
            evidence.joinpath("partial.tmp").write_text("unfinished")
            resources = SimpleNamespace(patients=Resource(evidence.parent, evidence.parent / "manifest.json"))
            settings = SimpleNamespace(mode="paired", directories=SimpleNamespace(system=root / "patients"))
            run(resources, Resource(directory, directory / "summary.json"), settings, SimpleNamespace(reporter=Mock()))
            manifest = files.read_json(directory / "publication/manifest.json")

            for artifact in manifest["artifacts"] + manifest["sources"]:
                self.assertEqual(files.digest(directory / artifact["path"]), artifact["sha256"])

            with zipfile.ZipFile(directory / "publication/publication-evidence.zip") as archive:
                self.assertEqual(archive.namelist(), ["source.xml"])

            with (directory / "publication/primary.csv").open(newline="", encoding="utf-8") as stream:
                rows = list(csv.DictReader(stream))

            self.assertEqual(len(rows), 9)
            self.assertEqual(rows[0]["difference_pp"], "50.0")
            prose = (directory / "publication/manuscript.txt").read_text(encoding="utf-8")
            self.assertIn("3/4 (75.0%) versus 1/4 (25.0%)", prose)
            self.assertIn("unresolved for 4 paired patients", prose)
            self.assertFalse(list(directory.rglob("*.tmp")))
            self.assertEqual(export._escape("A_1 & 50%"), r"A\_1 \& 50\%")

    def test_software_validation_and_subsets_are_labelled(self):
        records, plan, inputs, invocation = fixture()
        plan["dry_run"] = True
        report = summary.create(records, inputs, plan)
        text = manuscript.create(report, tables.create(records, plan), invocation)
        self.assertIn("SOFTWARE VALIDATION ONLY", text["scope"])
        report["status"] = "complete"
        report["source_cohort_cases"] = 281
        text = manuscript.create(report, tables.create(records, plan), invocation)
        self.assertIn("SELECTED-SUBSET RUN", text["scope"])


if __name__ == "__main__":
    unittest.main()
