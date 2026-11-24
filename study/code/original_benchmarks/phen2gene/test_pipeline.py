"""Failure, temporal-boundary and author-ranking contracts for the reconstruction."""

import hashlib
import http.server
import os
import tempfile
import threading
import unittest
import zipfile
from datetime import date
from pathlib import Path
from unittest.mock import patch

from . import acquisition, planning
from .dataset_intervals import select
from .dataset_normalization import generator
from .measurement.scoring import ranks


class AcquisitionTest(unittest.TestCase):
    def test_real_download_reuses_verified_bytes_and_discards_checksum_failure(self):
        payload = b"pinned original benchmark artifact\n"

        class Handler(http.server.BaseHTTPRequestHandler):
            requests = 0

            def do_GET(self):
                Handler.requests += 1
                self.send_response(200)
                self.send_header("Content-Length", str(len(payload)))
                self.end_headers()
                self.wfile.write(payload)

            def log_message(self, *args):
                pass

        server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()

        try:
            with tempfile.TemporaryDirectory() as temporary, patch.dict(os.environ, {"FAIRBENCH_ARTIFACT_CACHE": ""}):
                root = Path(temporary)
                specification = {"url": "http://127.0.0.1:" + str(server.server_port) + "/artifact",
                                 "bytes": len(payload), "sha256": hashlib.sha256(payload).hexdigest()}
                path = acquisition.obtain(specification, root / "artifact")
                stamp = path.stat().st_mtime_ns
                acquisition.obtain(specification, path)
                self.assertEqual(Handler.requests, 1)
                self.assertEqual(path.stat().st_mtime_ns, stamp)

                with self.assertRaises(ValueError):
                    acquisition.obtain({**specification, "sha256": "0" * 64}, root / "invalid")

                self.assertEqual(list(root.glob("invalid*")), [])

        finally:
            server.shutdown()
            server.server_close()
            thread.join()

    def test_traversal_is_rejected_and_partial_extraction_removed(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            archive = root / "bad.zip"

            with zipfile.ZipFile(archive, "w") as zipped:
                zipped.writestr("valid.txt", "partially extracted")
                zipped.writestr("../escape", "escape")

            with self.assertRaises(ValueError):
                with acquisition.workspace(root, "extract-") as work:
                    acquisition.extract_zip(archive, work)

            self.assertEqual([path.name for path in root.iterdir()], ["bad.zip"])

    def test_native_failure_cleans_prefix_but_preserves_other_terms(self):
        with tempfile.TemporaryDirectory() as temporary:
            work = Path(temporary)
            (work / "HP_0000001.partial").write_text("partial")
            (work / "unrelated").write_text("keep")

            with patch.object(generator, "_invoke", side_effect=TimeoutError("injected")):
                with self.assertRaises(TimeoutError):
                    generator.generate(work, "HP:0000001")

            self.assertEqual([path.name for path in work.iterdir()], ["unrelated"])


class TemporalTest(unittest.TestCase):
    def setUp(self):
        self.state = {"id": "old", "available_before": "2017-05-26",
                      "bundle": {"commit_date": "2017-05-26"}, "profiles": {"date": "2017-02-24"}}
        self.patient = {"patient_id": "case", "pmid": "1", "terms": ["HP:0000001"],
                        "input_sha256": "a" * 64,
                        "source_publication": {"lower": "2017-07-06", "requires_verification": False}}

    def test_same_day_snapshot_is_excluded(self):
        self.assertIsNone(select([self.state], "2017-05-26"))
        self.assertEqual(select([self.state], "2017-05-27"), self.state)

    def test_source_report_uses_main_study_method_without_claiming_first_appearance(self):
        job = planning.plan(self.patient, [self.state])
        self.assertIsNone(job["exclusion"])
        self.assertEqual(job["date_basis"], "source_publication")
        self.assertEqual(job["state"], self.state)

    def test_dry_run_is_explicitly_not_research_evidence(self):
        job = planning.plan(self.patient, [self.state], software_test=True)
        self.assertIsNone(job["exclusion"])
        self.assertTrue(job["software_test_only"])

    def test_reviewed_cutoff_controls_history_without_requiring_truth_gene(self):
        self.patient["date_review"] = {"status": "verified_first_case_report", "lower": "2017-05-26",
                                       "input_sha256": self.patient["input_sha256"], "reason": "Earlier report identifies this individual",
                                       "evidence": [{"url": "https://example.org/paper", "case": "1"}]}
        self.assertEqual(planning.plan(self.patient, [self.state])["exclusion"], "no_complete_prepublication_state")

    def test_unresolved_prior_identity_is_excluded_even_in_a_smoke_test(self):
        self.patient["date_review"] = {"status": "unresolved_prior_case_identity", "reason": "Earlier family; individual uncertain",
                                       "input_sha256": self.patient["input_sha256"], "evidence": [{"url": "https://example.org/paper"}]}
        job = planning.plan(self.patient, [self.state], software_test=True)
        self.assertEqual(job["exclusion"], "unresolved_prior_case_identity")

    def test_case_review_cannot_apply_to_changed_input(self):
        self.patient["date_review"] = {"status": "earlier_case_report", "lower": "2015-01-21", "reason": "Earlier case",
                                       "input_sha256": "b" * 64, "evidence": [{"url": "https://example.org/paper"}]}

        with self.assertRaisesRegex(ValueError, "does not match"):
            planning.plan(self.patient, [self.state])

    def test_uncertain_date_cannot_select_different_snapshots(self):
        later = {"id": "later", "available_before": "2017-06-15",
                 "bundle": {"commit_date": "2017-05-26"}, "profiles": {"date": "2017-06-15"}}
        self.patient["source_publication"] = {"lower": "2017-06-01", "upper": "2017-06-30", "requires_verification": False}
        self.assertEqual(planning.plan(self.patient, [self.state, later])["exclusion"], "publication_date_spans_dataset_boundary")

    def test_metadata_conflict_and_post_study_dates_are_excluded(self):
        self.patient["source_publication"]["requires_verification"] = True
        self.assertEqual(planning.plan(self.patient, [self.state])["exclusion"], "publication_date_requires_verification")
        self.patient["source_publication"]["requires_verification"] = False
        self.assertEqual(planning.plan(self.patient, [self.state], study_date=date(2017, 6, 1))["exclusion"],
                         "publication_after_study_date_or_uncertain")


class RankingTest(unittest.TestCase):
    def test_nonfinite_scores_cannot_silently_pass_as_ranks(self):
        for value in (float("nan"), float("inf"), -float("inf")):
            with self.assertRaisesRegex(ValueError, "Nonfinite"):
                ranks({1: ["TRUTH", value, "SeedGene", 1]}, "TRUTH", [{"OTHER"}] * 10)

    def test_absent_causal_gene_stays_failure_in_every_background(self):
        result = ranks({1: ["OTHER", 1.0, "SeedGene", 1]}, "TRUTH", [{"OTHER"}] * 10)
        self.assertIsNone(result["full_rank"])
        self.assertEqual(result["paper_rank"], 1000)
        self.assertEqual(result["candidate_count"], 1)

    def test_ties_and_author_background_median_are_preserved(self):
        scores = {1: ["A", 3.0, "SeedGene", 1], 2: ["B", 2.0, "SeedGene", 1],
                  3: ["TRUTH", 2.0, "SeedGene", 1]}
        result = ranks(scores, "TRUTH", [{"A", "B"}] * 5 + [set()] * 5)
        self.assertEqual(result["full_rank"], 3)
        self.assertEqual(result["paper_rank"], 2)
        self.assertEqual(result["full_tie_bounds"], [2, 3])


if __name__ == "__main__":
    unittest.main()
