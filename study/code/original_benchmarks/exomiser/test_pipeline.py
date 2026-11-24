"""Exercise scientific matching, temporal boundaries and owned-file failures."""

import hashlib
import io
import json
from pathlib import Path
import re
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch
import zipfile

from common import files
from original_benchmarks.exomiser import acquisition, planning, reference, transfers
from original_benchmarks.exomiser.engine import native
from original_benchmarks.exomiser.measurement import ranking


class RankingTest(unittest.TestCase):
    def test_round_before_ranking_and_use_worst_tie(self):
        genes = [{"geneIdentifier": {"geneId": "ENSG" + str(index)}, "geneSymbol": str(index), "combinedScore": score}
                 for index, score in enumerate((0.90001, 0.90002, 0.8))]
        rows = ranking.native(genes)
        self.assertEqual([row["rank"] for row in rows], [2, 2, 3])
        self.assertEqual([row["score"] for row in rows], [0.9, 0.9, 0.8])

    def test_original_truth_match_accepts_symbol_when_identifier_differs(self):
        case = {"genes": [{"valueId": "ensembl:ENSGold", "symbol": "SCO2"}]}
        rows = [{"gene_identifier": "ENSGnew", "gene_symbol": "SCO2", "rank": 3}]
        self.assertEqual(ranking.truth(case, rows), 3)

    def test_ensembl_namespace_case_does_not_force_symbol_only_matching(self):
        rows = [{"gene_identifier": "ENSG1", "gene_symbol": "DIFFERENT_SYMBOL", "rank": 3}]

        for prefix in ("ensembl", "ENSEMBL", "Ensembl"):
            with self.subTest(prefix=prefix):
                case = {"genes": [{"valueId": prefix + ":ENSG1", "symbol": "ORIGINAL_SYMBOL"}]}
                self.assertEqual(ranking.truth(case, rows), 3)

    def test_unrelated_namespace_is_not_stripped(self):
        case = {"genes": [{"valueId": "unrelated:ENSG1", "symbol": "ORIGINAL_SYMBOL"}]}
        rows = [{"gene_identifier": "ENSG1", "gene_symbol": "DIFFERENT_SYMBOL", "rank": 3}]
        self.assertIsNone(ranking.truth(case, rows))

    def test_extra_native_gene_prevents_a_false_match(self):
        one = {"gene_identifier": "ENSG1", "gene_symbol": "A", "score": 1, "rank": 1}
        two = {"gene_identifier": "ENSG2", "gene_symbol": "B", "score": 0, "rank": 2}
        self.assertFalse(ranking.compare([one], [one, two])["all_gene_scores_and_ranks_match"])

    def test_duplicate_output_identity_is_rejected(self):
        raw = b"gene_identifier\tgene_symbol\tscore\trank\nENSG1\tA\t1\t1\nENSG1\tA\t1\t1\n"

        with self.assertRaisesRegex(ValueError, "duplicate"):
            reference.parse(raw)

    def test_deep_inspection_rejects_optimistic_ties(self):
        raw = b"gene_identifier\tgene_symbol\tscore\trank\nENSG1\tA\t1\t1\nENSG2\tB\t1\t1\n"

        with self.assertRaisesRegex(ValueError, "pessimistic"):
            reference.parse(raw, inspect=True)


class CoverageTest(unittest.TestCase):
    def setUp(self):
        self.components = [{"component": kind, "release": release, "available_by": day, "accessible": True}
                           for kind in ("phenotype", "hg19")
                           for release, day in (("1711", "2017-12-12"), ("1802", "2018-03-07"))]
        self.case = {"patient_id": "case", "pmids": ["123"], "references": [], "input_sha256": "abc",
                     "source_publication": {"lower": "2018-03-07", "upper": "2018-03-07"}, "review": None}

    def test_same_day_release_is_excluded(self):
        result = planning.screen(self.case, self.components)
        self.assertEqual(result["phenotype_release"], "1711")
        self.assertEqual(result["metadata_status"], "source_date_supported")
        self.assertFalse(result["historical_pair_eligible"])
        self.assertFalse(result["first_case_publication_verified"])

    def test_uncertain_date_crossing_a_release_is_not_supported(self):
        self.case["source_publication"]["upper"] = "2018-03-31"
        self.assertEqual(planning.screen(self.case, self.components)["metadata_status"], "date_range_crosses_snapshot_availability")

    def test_known_re_report_does_not_use_the_later_source_date(self):
        self.case["review"] = {"status": "known_report_before_available_archives"}
        self.assertEqual(planning.screen(self.case, self.components)["metadata_status"], "known_report_before_available_archives")

    def test_both_phenotype_and_genome_must_precede_publication(self):
        self.assertEqual(planning.screen(self.case, self.components[:2])["metadata_status"], "no_demonstrably_accessible_prepublication_snapshot")


class TemporaryTest(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()

    def test_failed_archive_checksum_leaves_no_extraction(self):
        archive = self.root / "archive.zip"

        with zipfile.ZipFile(archive, "w") as stream:
            stream.writestr("data/file", b"bad data")
            stream.writestr("data/check.sha256", "0" * 64 + "  data/file\n")

        with self.assertRaisesRegex(ValueError, "SHA256"):
            acquisition.unpack(archive, self.root / "extracted", {"sha256": "1" * 64}, Mock())

        self.assertEqual([path.name for path in self.root.iterdir()], ["archive.zip"])

    def test_archive_traversal_is_rejected_without_writing_outside_owner(self):
        archive = self.root / "archive.zip"

        with zipfile.ZipFile(archive, "w") as stream:
            stream.writestr("../outside", b"bad")

        with self.assertRaisesRegex(ValueError, "Unsafe"):
            acquisition.unpack(archive, self.root / "extracted", {"sha256": "1" * 64}, Mock())

        self.assertFalse((self.root / "outside").exists())

    def test_workspace_cleans_on_interrupt(self):
        with self.assertRaises(KeyboardInterrupt):
            with acquisition.workspace(self.root, "worker-") as work:
                (work / "intermediate.bin").write_bytes(b"large temporary")
                raise KeyboardInterrupt()

        self.assertEqual(list(self.root.iterdir()), [])

    def test_native_process_is_reaped_after_interrupt(self):
        process = Mock()
        process.poll.return_value = None
        process.wait.side_effect = [KeyboardInterrupt(), 0]

        with patch.object(native.subprocess, "Popen", return_value=process):
            with self.assertRaises(KeyboardInterrupt):
                native._run(["java"], self.root, ["case"], Mock(), self.root / "native.log")

        process.kill.assert_called_once()
        self.assertEqual(process.wait.call_count, 2)


class TransferTest(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()
        self.payload = b"A public artifact spanning several blocks."
        self.specification = {"url": "https://example.org/archive", "sha256": hashlib.sha256(self.payload).hexdigest(),
                              "md5": hashlib.md5(self.payload).hexdigest(), "bytes": len(self.payload)}

    def response(self, request, **options):
        start, end = map(int, re.fullmatch(r"bytes=(\d+)-(\d+)", request.headers["Range"]).groups())
        stream = io.BytesIO(self.payload[start:end + 1])
        stream.status = 206
        stream.headers = {"Content-Range": f"bytes {start}-{end}/{len(self.payload)}"}

        return stream

    def test_atomic_download_and_second_call_are_idempotent(self):
        target = self.root / "archive.zip"

        with patch.object(transfers, "BLOCK_BYTES", 8), patch.object(transfers.urllib.request, "urlopen", side_effect=self.response) as get:
            transfers.obtain(self.specification, target)
            calls = get.call_count
            transfers.obtain(self.specification, target)
            self.assertEqual(get.call_count, calls)

        self.assertEqual(target.read_bytes(), self.payload)
        self.assertFalse(target.with_suffix(".zip.parts").exists())
        self.assertFalse(target.with_suffix(".zip.tmp").exists())

    def test_md5_failure_removes_rejected_payload_and_parts(self):
        target = self.root / "archive.zip"

        with patch.object(transfers, "BLOCK_BYTES", 8), patch.object(transfers.urllib.request, "urlopen", side_effect=self.response):
            with self.assertRaisesRegex(ValueError, "checksum"):
                transfers.obtain({**self.specification, "md5": "0" * 32}, target)

        self.assertEqual(list(self.root.iterdir()), [])

    def test_published_md5_without_sha256_still_verifies_whole_entity(self):
        target = self.root / "archive.zip"

        with patch.object(transfers, "BLOCK_BYTES", 8), patch.object(transfers.urllib.request, "urlopen", side_effect=self.response):
            transfers.obtain({**self.specification, "sha256": None}, target)

        self.assertEqual(files.digest(target), self.specification["sha256"])
        self.assertEqual(files.read_json(target.with_name("archive.zip.download.json"))["md5"], self.specification["md5"])

    def test_unpinned_parallel_transfer_is_refused(self):
        with self.assertRaisesRegex(ValueError, "checksum"):
            transfers.obtain({**self.specification, "sha256": None, "md5": None}, self.root / "archive.zip")

        self.assertEqual(list(self.root.iterdir()), [])

    def test_wrong_range_is_rejected_before_reading_body(self):
        response = io.BytesIO(b"wrong range")
        response.status = 200
        response.headers = {}

        with patch.object(transfers.urllib.request, "urlopen", return_value=response):
            with self.assertRaisesRegex(ValueError, "exact requested"):
                transfers._receive(self.specification, 0, 8, self.root / "chunk")

        self.assertFalse((self.root / "chunk").exists())


if __name__ == "__main__":
    unittest.main()
