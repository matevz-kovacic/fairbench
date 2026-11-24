"""Reject unrepresentable truth and unsupported sex before native scoring."""

from unittest.mock import patch

from pathlib import Path
import unittest
import tempfile

from patients import diagnosis, inputs, sex
from patients.models import UnsupportedPatient


class HardeningTests(unittest.TestCase):
    def test_truth_namespace_cannot_silently_become_not_ranked(self):
        gene = dict(status="Approved", symbol="GENE", entrez_id="1", ensembl_gene_id="ENSG1")
        with patch.object(diagnosis, "causal_gene", return_value=("HGNC:1", "GENE")):
            result = diagnosis.truth({}, {"HGNC:1": gene})
            assert result["entrez_id"] == "1"
            for key in ("entrez_id", "ensembl_gene_id"):
                with self.assertRaisesRegex(UnsupportedPatient, "identifier_unrepresentable"):
                    diagnosis.truth({}, {"HGNC:1": {**gene, key: ""}})


    def test_crlf_and_lf_genotypes_have_identical_meaning(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        tmp_path = Path(temporary.name)
        path = tmp_path / "background.vcf"
        line = "1\t123\t.\tA\tG\t.\tPASS\t.\tGT\t0/1"
        path.write_bytes((line + "\n").encode())
        expected = inputs._read(path)
        path.write_bytes((line + "\r\n").encode())
        assert inputs._read(path) == expected
        assert expected[0]["gt"] == "0/1"


    def test_unknown_preserved_and_other_explicitly_rejected(self):
        assert sex.exomiser("UNKNOWN_SEX") == "UNKNOWN_SEX"
        assert sex.lirical("UNKNOWN_SEX") == "UNKNOWN"
        for value in ("MALE", "FEMALE"):
            assert sex.exomiser(value) == sex.lirical(value) == value
        for native in (sex.exomiser, sex.lirical):
            with self.assertRaisesRegex(UnsupportedPatient, "unsupported_sex"):
                native("OTHER_SEX")
