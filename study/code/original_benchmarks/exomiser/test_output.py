"""Native output streaming preserves scores and cleans stalled or failed pipes."""

import hashlib
import io
import json
import os
from pathlib import Path
import stat
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import Mock

import ijson

from common import files
from original_benchmarks.exomiser.engine import native, output, projection
from original_benchmarks.exomiser.measurement import comparison, ranking


class ProjectionTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)

    def test_every_scored_gene_and_original_rounding_are_preserved(self):
        scores = [0.90001, 0.90002, 0.000001, 0.0, 0.12345, 0.99995]
        genes = [{"geneIdentifier": {"geneId": "ENSG" + str(index)}, "geneSymbol": str(index),
                  "combinedScore": score, "verboseAnnotations": ["not required" * 1000]}
                 for index, score in enumerate(scores)]
        genes.append({"geneIdentifier": {"geneId": "unscored"}, "geneSymbol": "unscored"})
        raw = json.dumps(genes).encode()
        destination = self.root / "scores.json"
        projection.project(io.BytesIO(raw), destination)
        captured = files.read_json(destination)

        self.assertEqual(ranking.native(captured), ranking.native(json.loads(raw)))
        self.assertEqual([gene["combinedScore"] for gene in captured["genes"]], scores)
        self.assertEqual(captured["native_output"], {"sha256": hashlib.sha256(raw).hexdigest(),
                                                   "bytes": len(raw), "gene_records": len(genes)})
        self.assertNotIn("verboseAnnotations", destination.read_text())
        self.assertLess(destination.stat().st_size, len(raw) // 10)

    def test_bad_json_never_publishes_a_partial_projection(self):
        for raw in (b"[", b'[{}', b'[] trailing', b'{"genes":[]}', b'[1]'):
            with self.subTest(raw=raw):
                destination = self.root / "scores.json"

                with self.assertRaises((ValueError, ijson.JSONError)):
                    projection.project(io.BytesIO(raw), destination)

                self.assertEqual(list(self.root.iterdir()), [])

    def test_duplicate_genes_still_fail_scientific_validation(self):
        gene = {"geneIdentifier": {"geneId": "ENSG1"}, "geneSymbol": "A", "combinedScore": 0.9}
        destination = self.root / "scores.json"
        projection.project(io.BytesIO(json.dumps([gene, gene]).encode()), destination)

        with self.assertRaisesRegex(ValueError, "repeats a gene"):
            ranking.native(files.read_json(destination))

    def test_comparison_reports_the_original_native_digest(self):
        raw = b'[{"geneIdentifier":{"geneId":"ENSG1"},"geneSymbol":"A","combinedScore":0.9}]'
        destination = self.root / "scores.json"
        projection.project(io.BytesIO(raw), destination)
        published = self.root / "published.tsv"
        published.write_text("gene_identifier\tgene_symbol\tscore\trank\nENSG1\tA\t0.9\t1\n")
        case = {"patient_id": "case", "input_sha256": "input", "genes": [{"symbol": "A"}]}
        row = comparison.record(case, published, destination, self.root)

        self.assertTrue(row["all_gene_scores_and_ranks_match"])
        self.assertEqual(row["native_output_sha256"], hashlib.sha256(raw).hexdigest())
        self.assertNotEqual(row["native_output_sha256"], files.digest(destination))

    def test_original_comparison_refuses_a_missing_capture_receipt(self):
        destination = self.root / "scores.json"
        files.write_json(destination, {"genes": [
            {"geneIdentifier": {"geneId": "ENSG1"}, "geneSymbol": "A", "combinedScore": 0.9}]})
        published = self.root / "published.tsv"
        published.write_text("gene_identifier\tgene_symbol\tscore\trank\nENSG1\tA\t0.9\t1\n")

        with self.assertRaisesRegex(ValueError, "capture receipt"):
            comparison.record({"genes": [{"symbol": "A"}]}, published, destination, self.root)


@unittest.skipUnless(hasattr(os, "mkfifo"), "POSIX pipes are exercised in the Docker image")
class CaptureTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.directory = self.root / "output"
        self.directory.mkdir()
        self.log = self.root / "capture.log"

    def test_batch_outputs_are_pipes_and_compact_outputs_are_removed(self):
        payload = b'[{"geneIdentifier":{"geneId":"ENSG1"},"geneSymbol":"A","combinedScore":0.9}]'

        with output.capture(self.directory, 2, self.log) as collector:
            for index in range(2):
                pipe = self.directory / (str(index) + "-exomiser.json")
                self.assertTrue(stat.S_ISFIFO(pipe.stat().st_mode))
                subprocess.run([sys.executable, "-c",
                                "import pathlib,sys;pathlib.Path(sys.argv[1]).write_bytes(bytes.fromhex(sys.argv[2]))",
                                str(pipe), payload.hex()], timeout=10, check=True)

            output.finish(collector, self.log)

            for path in output.paths(self.directory, 2):
                self.assertEqual(files.read_json(path)["native_output"]["bytes"], len(payload))

        self.assertEqual(list(self.directory.iterdir()), [])

    def test_interrupt_reaps_collector_waiting_for_native_writer(self):
        with self.assertRaises(KeyboardInterrupt):
            with output.capture(self.directory, 2, self.log) as collector:
                raise KeyboardInterrupt()

        self.assertIsNotNone(collector.poll())
        self.assertEqual(list(self.directory.iterdir()), [])

    def test_collector_failure_stops_native_execution_and_cleans_outputs(self):
        arguments = [sys.executable, "-c",
                     "import pathlib,time;pathlib.Path('output/0-exomiser.json').write_bytes(b'broken');time.sleep(60)"]

        with self.assertRaisesRegex(ValueError, "capture failed"):
            with output.capture(self.directory, 1, self.log) as collector:
                native._run(arguments, self.root, ["case"], Mock(), self.root / "native.log", collector=collector)

        self.assertIsNotNone(collector.poll())
        self.assertEqual(list(self.directory.iterdir()), [])


if __name__ == "__main__":
    unittest.main()
