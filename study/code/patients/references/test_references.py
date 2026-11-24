"""Reference bootstrap, byte-exact indexing and interruption-safe publication."""

import gzip
import hashlib
import json
import tempfile
import unittest
import zipfile
from datetime import date
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

from common import files
from . import genome, initialize, publications


class ReferenceTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()

    def test_fasta_index_uses_byte_offsets_and_short_final_lines(self):
        fasta = self.root / "reference.fa"
        fasta.write_bytes(b">1 description\nACGT\nAC\n>2\nTTA\n")
        index = self.root / "reference.fa.fai"
        genome.build_index(fasta, index)
        self.assertEqual(index.read_text(), "1\t6\t15\t4\t5\n2\t3\t26\t3\t4\n")

    def test_failed_decompression_removes_its_partial_fasta(self):
        archive = self.root / "reference.gz"
        archive.write_bytes(gzip.compress(b">1\nACGT\n")[:-5])
        destination = self.root / "reference.fa"

        with self.assertRaises(EOFError):
            genome.prepare(archive, destination, "0" * 64, "0" * 64)

        self.assertFalse(destination.exists())
        self.assertFalse(destination.with_suffix(".fa.tmp").exists())

    def test_inconsistent_fasta_wrapping_is_rejected(self):
        source = self.root / "bad.fa"
        source.write_bytes(b">1\nACGT\nA\nACGT\n")

        with self.assertRaisesRegex(ValueError, "wrapping"):
            genome.build_index(source, self.root / "bad.fai")

    def test_empty_directory_bootstraps_and_second_call_uses_no_network(self):
        fasta = b">1\nACGT\n"
        index = b"1\t4\t3\t4\t5\n"
        compressed = gzip.compress(fasta, mtime=0)
        genes = b"hgnc_id\tsymbol\nHGNC:1\tONE\n"
        digest = lambda value: hashlib.sha256(value).hexdigest()
        archive = self.root / "patients.zip"

        with zipfile.ZipFile(archive, "w") as output:
            output.writestr("one.json", json.dumps({"metaData": {"externalReferences": [{"id": "PMID:123"}]}}))

        source = SimpleNamespace(name="all_phenopackets.zip", path=archive, sha256=files.digest(archive))
        sources = SimpleNamespace(releases=[SimpleNamespace(files=[source])])
        settings = {"gene_identifiers_date": "2020-01-01", "gene_identifiers_url": "https://test/genes",
                    "gene_identifiers_sha256": digest(genes), "reference_url": "https://test/reference",
                    "reference_compressed_sha256": digest(compressed), "reference_sha256": digest(fasta),
                    "reference_index_sha256": digest(index), "normalizer": ["bcftools"]}

        def download(url, destination, *, expected_sha256):
            payload = genes if url.endswith("genes") else compressed
            self.assertEqual(digest(payload), expected_sha256)
            destination.parent.mkdir(parents=True, exist_ok=True)
            destination.write_bytes(payload)

            return destination

        def fetch(url, destination):
            files.write_json(destination, {"result": {"uids": ["123"], "123": {"uid": "123", "pubdate": "2020 Feb 2"}}})

        first = initialize(date(2021, 1, 1), self.root / "empty", sources, settings, download, fetch)
        no_network = Mock(side_effect=AssertionError("network on reuse"))
        second = initialize(date(2021, 1, 1), self.root / "empty", sources, settings, no_network, no_network)
        self.assertEqual(first, second)
        self.assertEqual(first.reference.read_bytes(), fasta)
        self.assertEqual(Path(str(first.reference) + ".fai").read_bytes(), index)
        self.assertIn("2020 Feb 2", first.publication_cache.read_text())
        no_network.assert_not_called()
        first.reference.write_bytes(b"changed")

        with self.assertRaisesRegex(ValueError, "changed"):
            initialize(date(2021, 1, 1), self.root / "empty", sources, settings, no_network, no_network)

    def test_pubmed_record_must_match_requested_identifier(self):
        with self.assertRaisesRegex(ValueError, "identity"):
            publications.parse({"result": {"uids": ["123"], "123": {"uid": "456"}}}, ["123"])
