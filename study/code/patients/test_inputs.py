"""Patient input publication, source spike removal and failure cleanup."""

import gzip
import io
import json
import shutil
import tarfile
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from . import backgrounds, inputs, variants
from .models import UnsupportedPatient


def packet():
    return {"subject": {"sex": "FEMALE"}, "interpretations": [{"diagnosis": {"genomicInterpretations": [
        {"interpretationStatus": "CAUSATIVE", "variantInterpretation": {"variationDescriptor": {
            "geneContext": {"valueId": "HGNC:1", "symbol": "GENE"},
            "vcfRecord": {"genomeAssembly": "hg38", "chrom": "chr1", "pos": 10, "ref": "A", "alt": "G"},
            "allelicState": {"id": "GENO:0000135"}}}}
    ]}}]}


def member(archive, name, payload):
    info = tarfile.TarInfo(name)
    info.size = len(payload)
    archive.addfile(info, io.BytesIO(payload))


class PatientInputTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        reference = self.root / "reference.fa"
        Path(str(reference) + ".fai").write_text("1\t100\t0\t100\t101\n")
        self.handle = SimpleNamespace(directory=self.root, reference=reference, normalizer=("bcftools",),
                                      backgrounds_repository=self.root / "repository.tar.gz", backgrounds_vcfs=self.root / "vcfs.tar")
        self.case = {"patient_id": "case", "assembly": "hg38", "sex": "FEMALE", "excluded_hpo_ids": [], "hpo_ids": ["HP:0000001"],
                     "source_sha256": "abc", "exclusion": "", "variants": variants.causal_variants(packet())[0]}
        self.background = self.root / "background.vcf"
        inputs._write(self.background, [{"chrom": "1", "pos": 20, "ref": "A", "alt": "C", "gt": "0/1"}], reference)

    def normalize(self, handle, source, destination):
        shutil.copyfile(source, destination)

        return ["test normalizer"]

    def test_input_reuse_verifies_digest_without_running_normalizer(self):
        with (patch.object(backgrounds, "donors", return_value=[{"case_id": "donor"}]),
              patch.object(backgrounds, "certified", return_value=self.background),
              patch.object(inputs, "_normalize", side_effect=self.normalize)):
            first = inputs.prepare_input(self.handle, self.case)

        with patch.object(inputs, "_normalize", side_effect=AssertionError("must reuse")):
            self.assertEqual(inputs.prepare_input(self.handle, self.case), first)

        first.vcf.write_text("corrupted")

        with self.assertRaisesRegex(ValueError, "changed"):
            inputs.prepare_input(self.handle, self.case)

    def test_interruption_removes_module_owned_temporaries(self):
        with patch.object(inputs, "_normalize", side_effect=KeyboardInterrupt):
            with self.assertRaises(KeyboardInterrupt):
                inputs.prepare_input(self.handle, self.case)

        self.assertFalse(list(self.root.rglob("prepare-*")))
        self.assertFalse(list(self.root.rglob("*.tmp")))

    def test_failed_patient_reference_check_never_publishes_input(self):
        with patch.object(inputs, "_normalize", side_effect=UnsupportedPatient("reference mismatch")):
            with self.assertRaises(UnsupportedPatient):
                inputs.prepare_input(self.handle, self.case)

        self.assertFalse(list((self.root / "inputs").rglob("patient.vcf")))

    def test_certified_background_roundtrip_removes_only_its_documented_spike(self):
        self._archives()
        donor = {"case_id": "case_0001", "background_sex": "female"}
        clean = backgrounds.certified(self.handle, donor)
        rows = inputs._read(clean)
        self.assertEqual([row["pos"] for row in rows], [20])
        self.assertEqual(backgrounds.certified(self.handle, donor), clean)

    def test_missing_documented_spike_refuses_background_and_cleans_temp(self):
        self._archives(genotype="1/1")

        with self.assertRaises(UnsupportedPatient):
            backgrounds.certified(self.handle, {"case_id": "case_0001"})

        self.assertFalse(list(self.root.rglob("*.tmp")))
        self.assertFalse((self.root / "backgrounds" / "case_0001.vcf").exists())

    def _archives(self, genotype="0/1"):
        with tarfile.open(self.handle.backgrounds_repository, "w:gz") as archive:
            member(archive, "repo/cohort/reference/case_0001.json", json.dumps(packet()).encode())

        source = ('##fileformat=VCFv4.2\n#CHROM\tPOS\tID\tREF\tALT\tQUAL\tFILTER\tINFO\tFORMAT\tcase_0001\n'
                  f'chr1\t10\t.\tA\tG\t.\t.\t.\tGT\t{genotype}\n'
                  'chr1\t20\t.\tA\tC\t.\t.\t.\tGT\t0/1\n')

        with tarfile.open(self.handle.backgrounds_vcfs, "w") as archive:
            member(archive, "vcf/case_0001.vcf.gz", gzip.compress(source.encode()))
