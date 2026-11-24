"""Common preparation owns writes; consumers only read published patient inputs."""

import json
import unittest
from pathlib import Path
from unittest.mock import patch

from common import files
from . import batch, inputs
from .models import UnsupportedPatient
from . import test_preparation


class BatchTests(unittest.TestCase):
    setUp = test_preparation.PreparationTests.setUp
    normalize = test_preparation.PreparationTests.normalize

    def cases(self, *rows):
        self.handle.patients.write_text("".join(json.dumps(row) + "\n" for row in rows), encoding="utf-8")

    def test_batch_publishes_ready_and_unavailable_inputs_without_changing_catalogue(self):
        excluded = {**self.case, "patient_id": "excluded", "exclusion": "no causal variant"}
        self.cases(self.case, excluded)
        before = self.handle.patients.read_bytes()

        with patch.object(inputs, "_normalize", side_effect=self.normalize):
            prepared = batch.prepare(self.handle)

        self.assertEqual(prepared.entries["first"]["status"], "ready")
        self.assertEqual(prepared.entries["excluded"]["status"], "unavailable")
        self.assertEqual(self.handle.patients.read_bytes(), before)

        with self.assertRaisesRegex(UnsupportedPatient, "no causal variant"):
            inputs.read_input(prepared, excluded)

    def test_unavailable_variant_input_does_not_exclude_a_phenotype_patient(self):
        self.cases(self.case)

        with patch.object(inputs, "_normalize", side_effect=UnsupportedPatient("reference mismatch")):
            prepared = batch.prepare(self.handle)

        self.assertEqual(prepared.entries["first"]["reason"], "reference mismatch")
        self.assertEqual(json.loads(self.handle.patients.read_text())["exclusion"], "")

    def test_completed_batch_is_reused_without_preparation_or_large_hashing(self):
        self.cases(self.case)

        with patch.object(inputs, "_normalize", side_effect=self.normalize):
            first = batch.prepare(self.handle)

        with patch.object(inputs, "prepare_input", side_effect=AssertionError("must not prepare again")):
            self.assertEqual(batch.prepare(self.handle), first)

    def test_interruption_never_publishes_readiness_and_cleans_scratch(self):
        self.cases(self.case)

        with patch.object(inputs, "_normalize", side_effect=KeyboardInterrupt):
            with self.assertRaises(KeyboardInterrupt):
                batch.prepare(self.handle)

        self.assertFalse((self.handle.directory / "inputs.json").exists())
        self.assertFalse(list(self.root.rglob("*.tmp")))
        self.assertFalse(list(self.root.rglob("prepare-*")))

    def test_consumption_does_not_write_hash_or_invoke_normalization(self):
        self.cases(self.case)

        with patch.object(inputs, "_normalize", side_effect=self.normalize):
            prepared = batch.prepare(self.handle)

        before = {path: (path.stat().st_mtime_ns, files.digest(path)) for path in self.root.rglob("*") if path.is_file()}

        with (patch.object(inputs, "prepare_input", side_effect=AssertionError("read only")),
              patch.object(files, "digest", side_effect=AssertionError("do not rescan VCFs")),
              patch.object(Path, "mkdir", side_effect=AssertionError("read only"))):
            actual = inputs.read_input(prepared, self.case)
            self.assertEqual(actual.sha256, prepared.entries["first"]["vcf_sha256"])

        after = {path: (path.stat().st_mtime_ns, files.digest(path)) for path in self.root.rglob("*") if path.is_file()}
        self.assertEqual(before, after)

    def test_missing_published_vcf_is_an_error_and_never_reconstructed(self):
        self.cases(self.case)

        with patch.object(inputs, "_normalize", side_effect=self.normalize):
            prepared = batch.prepare(self.handle)

        actual = inputs.read_input(prepared, self.case)
        actual.vcf.unlink()

        with patch.object(inputs, "prepare_input", side_effect=AssertionError("must not repair")):
            with self.assertRaisesRegex(ValueError, "missing or changed"):
                inputs.read_input(prepared, self.case)
