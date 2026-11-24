"""Actual serialized zero scores, log errors, truncation and empty candidate sets."""

import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from . import native


class NativeOutputTests(unittest.TestCase):
    def read(self, rows, count=None, extra=""):
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "genes.jsonl"
            path.write_text("\n".join(json.dumps(row) for row in rows))
            return native.read(path, f"Analysed sample PATIENT with {len(rows) if count is None else count} genes containing 4 filtered variants\n" + extra)

    def test_omitted_zero_score_is_valid(self):
        candidates, count = self.read([{"geneIdentifier": {"ensemblId": "ENSG1", "entrezId": "1"}}])
        self.assertEqual(candidates[0]["score"], 0)
        self.assertEqual(count, 4)

    def test_valid_empty_candidate_set(self):
        self.assertEqual(self.read([])[0], [])

    def test_truncated_output_is_a_failure(self):
        with self.assertRaisesRegex(ValueError, "truncated"):
            self.read([], count=1)

    def test_logged_error_is_a_failure(self):
        with self.assertRaisesRegex(ValueError, "ERROR"):
            self.read([], extra="2026-10-24 ERROR failed database query\n")

    def test_duplicate_gene_is_a_failure(self):
        row = {"geneIdentifier": {"entrezId": "1"}}

        with self.assertRaisesRegex(ValueError, "Duplicate"):
            self.read([row, row])


class NativeCleanupTests(unittest.TestCase):
    def test_logged_error_removes_all_native_files_before_propagation(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            normalized = {"interval": {"assembly": "hg38", "genome": {"release": "2402"}, "phenotype": {"release": "2402"}},
                          "data_directory": root, "artifacts": [{"role": "network", "files": [{"name": "network.gz"}]}]}
            patient = SimpleNamespace(assembly="hg38", vcf=root / "patient.vcf", sex="FEMALE", excluded_hpo_ids=(), hpo_ids=("HP:0000001",), sha256="frozen")
            engine = {"runtime": {"identity": {"java": "java"}, "jar": root / "engine.jar"}}

            def execute(arguments, workspace, label, cwd):
                sample = json.loads((cwd / "sample.json").read_text())
                self.assertEqual(set(sample), {"genomeAssembly", "vcf", "proband", "sex", "hpoIds"})
                (cwd / "patient.jsonl").write_text("")
                log = cwd / "analysis.log"
                log.write_text("2026-10-24 ERROR invalid database\n")

                return {"log": str(log), "exit": 0, "seconds": 1}

            with patch.object(native.java, "execute", side_effect=execute):
                with self.assertRaisesRegex(RuntimeError, "invalid database"):
                    native.run(patient, normalized, engine, root / "analysis.yml", root / "work")

            self.assertFalse(list((root / "work").iterdir()))
