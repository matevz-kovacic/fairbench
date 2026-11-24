"""Local preparation preserves scientific bytes and owns every temporary copy."""

import gzip
import json
import shutil
import tarfile
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

from common import files
from . import backgrounds, inputs, preparation
from .models import PatientCatalogue
from .test_inputs import member, packet


class PreparationTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        reference = self.root / "reference.fa"
        reference.write_text(">1\n" + "A" * 100 + "\n", encoding="utf-8", newline="\n")
        Path(str(reference) + ".fai").write_text("1\t100\t3\t100\t101\n", encoding="utf-8")
        repository, vcfs = self.root / "repository.tar.gz", self.root / "vcfs.tar"

        with tarfile.open(repository, "w:gz") as archive:
            member(archive, "repo/cohort/background_assignment.csv", b"case_id,background_sex\ncase_0001,female\n")
            member(archive, "repo/cohort/reference/case_0001.json", json.dumps(packet()).encode())

        payload = (b"##fileformat=VCFv4.2\n#CHROM\tPOS\tID\tREF\tALT\tQUAL\tFILTER\tINFO\tFORMAT\tsample\n"
                   b"chr1\t10\t.\tA\tG\t.\t.\t.\tGT\t0/1\nchr1\t20\t.\tA\tC\t.\t.\t.\tGT\t0/1\n")

        with tarfile.open(vcfs, "w") as archive:
            member(archive, "vcf/case_0001.vcf.gz", gzip.compress(payload))

        manifest = self.root / "manifest.json"
        dependencies = {name: files.identity(path) for name, path in (
            ("reference", reference), ("reference_index", Path(str(reference) + ".fai")),
            ("backgrounds_repository", repository), ("backgrounds_vcfs", vcfs))}
        files.write_json(manifest, {"dependencies": dependencies})
        self.handle = PatientCatalogue(self.root / "prepared", manifest, self.root / "patients.jsonl",
                                       repository, vcfs, reference, ("bcftools",))
        self.case = {"patient_id": "first", "source_sha256": "case", "exclusion": "", "assembly": "hg38",
                     "sex": "FEMALE", "excluded_hpo_ids": [], "hpo_ids": ["HP:0000001"],
                     "variants": [{"chrom": "1", "pos": 30, "ref": "A", "alt": "G", "gt": "0/1"}]}

    def normalize(self, handle, source, destination):
        shutil.copyfile(source, destination)

        return ["test normalizer"]

    def test_local_resources_and_inventory_are_acquired_once_for_multiple_patients(self):
        with (preparation.input_session(self.handle) as runtime,
              patch.object(backgrounds, "inventory", wraps=backgrounds.inventory) as inventory,
              patch.object(files, "copy_atomic", wraps=files.copy_atomic) as copy,
              patch.object(inputs, "_normalize", side_effect=self.normalize) as normalize):
            first = inputs.prepare_input(self.handle, self.case, runtime=runtime)
            second = inputs.prepare_input(self.handle, {**self.case, "patient_id": "second"}, runtime=runtime)
            work = runtime.directory
            inventory.assert_called_once()
            copied_sources = {call.args[0] for call in copy.call_args_list if call.args[1].parent == work}
            self.assertEqual(copied_sources, {self.handle.reference, Path(str(self.handle.reference) + ".fai"),
                                             self.handle.backgrounds_repository, self.handle.backgrounds_vcfs})
            self.assertEqual(len(copy.call_args_list), 6)

            for call in normalize.call_args_list:
                self.assertTrue(call.args[0].reference.is_relative_to(work))
                self.assertTrue(call.args[1].is_relative_to(work))
                self.assertTrue(call.args[2].is_relative_to(work))

        self.assertFalse(work.exists())
        self.assertTrue(first.vcf.exists())
        self.assertTrue(second.vcf.exists())
        self.assertTrue(self.handle.reference.exists())

    def test_local_and_original_paths_produce_identical_vcfs_and_receipts(self):
        original = replace(self.handle, directory=self.root / "original")

        with patch.object(inputs, "_normalize", side_effect=self.normalize):
            before = inputs.prepare_input(original, self.case)

            with preparation.input_session(self.handle) as runtime:
                after = inputs.prepare_input(self.handle, self.case, runtime=runtime)

        self.assertEqual(before.vcf.read_bytes(), after.vcf.read_bytes())
        self.assertEqual(files.read_json(before.manifest), files.read_json(after.manifest))

    def test_completed_input_reuse_does_not_allocate_local_resources(self):
        with patch.object(inputs, "_normalize", side_effect=self.normalize):
            expected = inputs.prepare_input(self.handle, self.case)

        with (preparation.input_session(self.handle) as runtime,
              patch.object(files, "copy_atomic", side_effect=AssertionError("must reuse"))):
            actual = inputs.prepare_input(self.handle, self.case, runtime=runtime)
            self.assertIsNone(runtime.directory)

        self.assertEqual(actual, expected)

    def test_normalizer_interruption_cleans_working_copies_and_keeps_sources(self):
        work = None

        with self.assertRaises(KeyboardInterrupt):
            with preparation.input_session(self.handle) as runtime:
                runtime.local
                work = runtime.directory

                with patch.object(inputs, "_normalize", side_effect=KeyboardInterrupt):
                    inputs.prepare_input(self.handle, self.case, runtime=runtime)

        self.assertFalse(work.exists())
        self.assertTrue(self.handle.reference.exists())
        self.assertFalse(list(self.handle.directory.rglob("patient.vcf")))
        self.assertFalse(list(self.handle.directory.rglob("prepare-*")))

    def test_source_checksum_failure_cleans_partial_staging(self):
        self.handle.reference.write_bytes(self.handle.reference.read_bytes().replace(b"A", b"C", 1))
        held = []
        copy = files.copy_atomic

        def copying(source, destination, **options):
            held.append(destination.parent)

            return copy(source, destination, **options)

        with self.assertRaisesRegex(ValueError, "SHA-256"):
            with preparation.input_session(self.handle) as runtime, patch.object(files, "copy_atomic", side_effect=copying):
                runtime.local

        self.assertTrue(held)
        self.assertTrue(all(not path.exists() for path in held))

    def test_staging_interruption_cleans_already_copied_sources(self):
        held = []
        copy = files.copy_atomic

        def copying(source, destination, **options):
            held.append(destination.parent)

            if len(held) == 2:
                raise KeyboardInterrupt

            return copy(source, destination, **options)

        with self.assertRaises(KeyboardInterrupt):
            with preparation.input_session(self.handle) as runtime, patch.object(files, "copy_atomic", side_effect=copying):
                runtime.local

        self.assertEqual(len(held), 2)
        self.assertFalse(held[0].exists())

    def test_cleanup_error_does_not_replace_the_primary_error(self):
        original = ValueError("normalization failed")

        with patch.object(preparation, "ExitStack") as stack:
            stack.return_value.close.side_effect = OSError("cleanup failed")

            with self.assertRaises(ValueError) as caught:
                with preparation.input_session(self.handle):
                    raise original

        self.assertIs(caught.exception, original)
        self.assertIn("cleanup failed", original.__notes__[0])

    def test_duplicate_background_members_are_rejected(self):
        with tarfile.open(self.handle.backgrounds_vcfs, "a") as archive:
            member(archive, "duplicate/case_0001.vcf.gz", b"duplicate")

        with self.assertRaisesRegex(ValueError, "Duplicate background VCF"):
            backgrounds.inventory(self.handle)
