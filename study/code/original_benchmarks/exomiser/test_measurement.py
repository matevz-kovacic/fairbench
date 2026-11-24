"""Discrepancies are reported; malformed outputs and execution errors still fail."""

from contextlib import contextmanager
import gzip
import io
import json
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from common import files
from original_benchmarks.exomiser import execution, measurement, reporting
from original_benchmarks.exomiser.configuration import read_settings
from original_benchmarks.exomiser.engine import projection
from original_benchmarks.exomiser.models import Resource


class MeasurementTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name).resolve()
        self.settings = read_settings(data_root=self.root / "data", results_directory=self.root / "results")
        self.study = SimpleNamespace(directory=self.settings.directories.results, reporter=Mock(), dry_run=False)
        self.study.directory.mkdir(parents=True)
        (self.study.directory / "implementation.zip").write_bytes(b"software test fixture")
        owners = {}

        for name in ("engine", "patients", "reference", "plan"):
            directory = self.settings.directories.system / name
            directory.mkdir(parents=True)
            owners[name] = Resource(directory, directory / "manifest.json")

        self.resources = SimpleNamespace(**owners)
        self.calls = 0
        self.fail_batch = None
        self.malformed = False
        self.prepare(2)

    def prepare(self, count):
        identifiers = [f"patient-{index:03d}" for index in range(count)]
        cases = [{"patient_id": identifier, "input_sha256": "input-" + identifier,
                  "genes": [{"symbol": "GENE", "valueId": "ENSG1"}]} for identifier in identifiers]
        counts = {"total": count, "found": count, "top_k": {str(k): count for k in (1, 3, 5, 10)}}
        files.write_json(self.resources.patients.manifest, {"cases": cases})
        files.write_json(self.resources.engine.manifest, {})
        files.write_json(self.resources.plan.manifest, {"replay_patients": identifiers,
                         "coverage": [{"patient_id": identifier, "metadata_status": "unverified"} for identifier in identifiers]})
        files.write_json(self.resources.reference.manifest, {"counts": counts, "published_count_match": True,
                         "rows": [{"patient_id": identifier, "rank": 1} for identifier in identifiers]})

        for name in ("reference", "plan"):
            files.write_json(self.study.directory / (name + ".json"), files.read_json(getattr(self.resources, name).manifest))

        directory = self.resources.reference.directory / "rankings"
        directory.mkdir(exist_ok=True)

        for identifier in identifiers:
            (directory / (identifier + ".tsv")).write_text("gene_identifier\tgene_symbol\tscore\trank\nENSG1\tGENE\t0.9\t1\n")

    @contextmanager
    def evaluate(self, engine, patients, identifiers, directory, reporter, log):
        self.calls += 1

        if self.calls == self.fail_batch:
            raise RuntimeError("native execution failed")

        directory.mkdir(parents=True, exist_ok=True)

        with tempfile.TemporaryDirectory(dir=directory) as temporary:
            paths = {}

            for identifier in identifiers:
                score = 0.8 if identifier == "patient-000" else 0.9
                rows = [{"geneIdentifier": {"geneId": "ENSG1"}, "geneSymbol": "GENE", "combinedScore": score}]

                if self.malformed:
                    rows *= 2

                path = Path(temporary) / (identifier + ".json")
                projection.project(io.BytesIO(json.dumps(rows).encode()), path)
                paths[identifier] = path

            yield paths, {}

    def run_measurement(self):
        with patch.object(measurement.native, "evaluate", side_effect=self.evaluate):
            return measurement.run(self.resources, self.settings, self.study)

    def test_mismatch_does_not_skip_later_case_or_claim_successful_reproduction(self):
        result = self.run_measurement()
        summary = files.read_json(result.manifest)
        self.assertEqual(summary["native_cases"], 2)
        self.assertEqual(summary["matched_native_cases"], 1)
        self.assertEqual(summary["mismatched_native_cases"], 1)
        self.assertFalse(summary["all_replayed_genes_match"])
        self.assertEqual(summary["reproduction_status"], "discrepancies_found")
        records = [json.loads(line) for line in (self.study.directory / "native-comparisons.jsonl").read_text().splitlines()]
        self.assertEqual([row["all_gene_scores_and_ranks_match"] for row in records], [False, True])

        with gzip.open(self.study.directory / records[0]["difference_file"], "rt") as stream:
            self.assertIn("ENSG1\tGENE\t0.9\t1\t0.8\t1", stream.read())

        self.assertEqual(list((self.settings.directories.system / "work").iterdir()), [])
        reporting.run(self.resources, result, self.settings, self.study)
        prose = (self.study.directory / "publication/results.txt").read_text()
        self.assertIn("1/2", prose)
        self.assertIn("Exact reproduction was not established", prose)
        self.assertIn("No contamination effect is estimated", prose)
        execution.complete(self.study, result)
        self.assertEqual(files.read_json(self.study.directory / "complete.json")["reproduction_status"], "discrepancies_found")
        self.assertEqual(self.study.reporter.update.call_args.kwargs["stage"], "replay discrepancies recorded")

    def test_malformed_native_output_is_not_treated_as_a_reproduction_finding(self):
        self.malformed = True

        with self.assertRaisesRegex(ValueError, "repeats a gene"):
            self.run_measurement()

        self.assertFalse((self.study.directory / "summary.json").exists())
        self.assertEqual(list((self.settings.directories.system / "work").iterdir()), [])

    def test_later_execution_failure_preserves_completed_batch_without_completion_summary(self):
        self.prepare(65)
        self.fail_batch = 2

        with self.assertRaisesRegex(RuntimeError, "native execution failed"):
            self.run_measurement()

        lines = (self.study.directory / "native-comparisons.jsonl").read_text().splitlines()
        self.assertEqual(len(lines), 64)
        self.assertFalse((self.study.directory / "summary.json").exists())
        self.assertFalse((self.study.directory / "native-comparisons.jsonl.tmp").exists())


if __name__ == "__main__":
    unittest.main()
