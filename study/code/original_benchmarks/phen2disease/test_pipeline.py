"""
Unit: original_benchmarks.phen2disease.test_pipeline
Layer: Tests
Purpose: Verify temporal, identity, paired-report and resource-ownership boundaries.
Contract: Synthetic results test arithmetic only; never publish them as study data.
"""

import hashlib
import http.server
import os
import tempfile
import threading
import unittest
from datetime import date
from pathlib import Path
from unittest.mock import patch

from . import acquisition, dataset_intervals, planning
from .dataset_normalization import ontology
from .measurement.ranking import rank, success
from .patients import dating
from .reporting import analysis, document, export


def catalogue():
    return [{"kind": kind, "date": "2015-01-01", "path": kind, "url": "https://example.org/" + kind,
             "date_basis": "exact", "git_blob_sha1": "a" * 40} for kind in dataset_intervals.KINDS]


def patient():
    return {"patient_id": "cohort1/a", "terms": ["HP:0000002"], "gene_symbol": "GENE", "gene_id": "1",
            "disease_id": "OMIM:1", "gene_identity_issue": None, "source_identifier_repeated": False,
            "publication": {"lower": "2016-01-01", "upper": "2016-01-01"}, "date_exclusion": None}


class TemporalTest(unittest.TestCase):
    def test_same_day_and_missing_components_are_not_eligible(self):
        self.assertIsNone(dataset_intervals.select(catalogue(), "2015-01-01"))
        self.assertIsNotNone(dataset_intervals.select(catalogue(), "2015-01-02"))
        self.assertIsNone(dataset_intervals.select(catalogue()[:-1], "2016-01-01"))

    def test_date_range_must_select_one_complete_state(self):
        case = patient()
        case["publication"] = {"lower": "2015-02-01", "upper": "2015-03-01"}
        newer = {**catalogue()[0], "date": "2015-02-15", "path": "new", "url": "https://example.org/new"}
        job = planning.plan(case, [*catalogue(), newer], date(2026, 10, 30))
        self.assertEqual(job["exclusion"], "publication_range_spans_snapshot_boundary")

    def test_valid_numeric_truth_is_not_excluded_when_absent_from_reference(self):
        cases = [patient()]
        planning._identities(cases, {})
        self.assertIsNone(cases[0]["gene_identity_issue"])
        self.assertIsNone(planning.plan(cases[0], catalogue(), date(2026, 10, 30))["exclusion"])

    def test_literal_label_is_not_silently_repaired(self):
        case = patient()
        case.update(gene_id=None, gene_symbol="BCRA1")
        planning._identities([case], {"BRCA1": ["672"]})
        self.assertEqual(case["gene_symbol"], "BCRA1")
        self.assertEqual(case["gene_identity_issue"], "literal_truth_gene_identity_unresolved")

    def test_earlier_reviewed_case_counts_even_when_later_source_pmid_is_shared(self):
        case = {**patient(), "pmid": "123", "doi": None}
        earlier = {**case, "patient_id": "cohort1/earlier", "publication": {"lower": "2015-01-01", "upper": "2015-01-01"}}
        self.assertEqual(planning._status(case, [case, earlier]), "known")
        planning._strata([case, earlier])
        self.assertEqual(case["stratum"], "established_association")
        self.assertEqual(earlier["stratum"], "new_disease_gene")

    def test_earlier_uncertain_version_does_not_assert_new_gene(self):
        case = {**patient(), "pmid": "123", "doi": None}
        earlier = {**case, "publication": {"lower": "2015-01-01", "upper": "2016-01-01"}}
        self.assertEqual(planning._status(case, [case, earlier]), "unresolved")

    def test_known_earlier_report_is_bound_to_original_bytes(self):
        case = {"input_sha256": "a", "source_publication": {"lower": "2016-01-01"}}
        review = {"input_sha256": "a", "reason": "same family and variant", "evidence": ["primary article"],
                  "status": "earlier_case_report", "lower": "2015-01-01"}
        self.assertEqual(dating.reviewed(case, review)[0]["lower"], "2015-01-01")
        review["input_sha256"] = "b"

        with self.assertRaisesRegex(ValueError, "not bound"):
            dating.reviewed(case, review)


class OntologyTest(unittest.TestCase):
    def test_canonical_alias_precedence_and_part_of_are_preserved(self):
        raw = b"format-version: 1.2\n[Term]\nid: HP:0000001\nname: All\n[Term]\nid: HP:0000002\nalt_id: HP:0000003\nis_a: HP:0000001\n[Term]\nid: HP:0000003\nrelationship: part_of HP:0000002\n[Term]\nid: HP:0000004\nis_obsolete: true\nreplaced_by: unknown\n"

        with tempfile.TemporaryDirectory() as temporary:
            graph, report = ontology.read(raw, Path(temporary) / "hp.obo", "2015-01-01")
            self.assertEqual(graph.parents["HP:0000003"], ("HP:0000002",))
            self.assertEqual(graph.resolve("HP:0000003"), "HP:0000003")
            self.assertIsNone(graph.resolve("HP:0000004"))
            self.assertEqual(len(report["repairs"]), 3)


class AcquisitionTest(unittest.TestCase):
    def test_real_http_git_pin_is_verified_before_publication_and_reused(self):
        payload = b"historical component\n"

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
                specification = {"url": "http://127.0.0.1:" + str(server.server_port) + "/file", "bytes": len(payload),
                                 "git_blob_sha1": hashlib.sha1(("blob " + str(len(payload)) + "\0").encode() + payload).hexdigest()}
                path = acquisition.obtain(specification, root / "valid")
                stamp = path.stat().st_mtime_ns
                acquisition.obtain(specification, path)
                self.assertEqual(Handler.requests, 1)
                self.assertEqual(path.stat().st_mtime_ns, stamp)

                with self.assertRaisesRegex(ValueError, "Git object"):
                    acquisition.obtain({**specification, "git_blob_sha1": "0" * 40}, root / "bad")

                self.assertFalse(list(root.glob("bad*")))
                self.assertFalse(list(root.glob("verify-*")))

        finally:
            server.shutdown()
            server.server_close()
            thread.join()

    def test_owned_scratch_is_removed_on_interruption(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)

            with self.assertRaises(KeyboardInterrupt):
                with acquisition.workspace(root, "native-") as work:
                    (work / "intermediate.bin").write_bytes(b"intermediate")
                    raise KeyboardInterrupt()

            self.assertEqual(list(root.iterdir()), [])


def report_fixture():
    records, jobs = [], []

    for index, (pmid, ref, old) in enumerate((("1", True, False), ("1", True, False), ("2", True, False), ("3", False, True))):
        row = {"patient_id": "case" + str(index), "cohort": "cohort1", "pmid": pmid, "doi": None,
               "gene_symbol": "GENE", "gene_id": "1", "disease_id": None, "stratum": "unresolved", "exclusion": None,
               "component_age_days": {"ontology": 30, "profiles": 60, "genes": 60}, "software_test_only": False,
               "arms": {arm: {"gene": rank({"1": 2 if hit else 0, "2": 1}, "1"), "disease": rank({}, None)}
                        for arm, hit in (("rebuilt_reference", ref), ("historical", old))}}
        records.append(row)
        jobs.append({"patient": {"patient_id": row["patient_id"]}, "exclusion": None})

    return records, {"jobs": jobs, "dry_run": False}


class ReportingTest(unittest.TestCase):
    def test_ties_and_absent_targets_are_not_arbitrary_successes(self):
        result = rank({"a": 1.0, "b": 1.0, "c": 1.0}, "b")
        self.assertEqual((result["best"], result["worst"]), (1, 3))
        self.assertAlmostEqual(success(result, 1), 1 / 3)
        self.assertEqual(success(result, 1, "worst"), 0)
        self.assertEqual(success(result, 1, "best"), 1)
        self.assertEqual(success(rank({"a": 0}, "missing"), 100), 0)

    def test_clustered_paired_estimate_does_not_pool_cohorts(self):
        records, plan = report_fixture()
        analysis.validate(records, plan)
        calculated = analysis.calculate(records, plan)
        row = calculated["primary"][0]
        self.assertEqual((row["n"], row["publication_clusters"], row["difference_pp"]), (4, 3, 50))
        self.assertLess(row["difference_ci_low_pp"], 0)
        self.assertGreater(row["difference_ci_high_pp"], 0)
        self.assertTrue(all(row["cohort"] == "cohort1" for row in calculated["comparisons"]))
        self.assertTrue(all(row["n"] == 0 for row in calculated["comparisons"] if row["target"] == "disease"))

    def test_incomplete_pairs_cannot_be_reported_and_smoke_has_no_ci(self):
        records, plan = report_fixture()
        del records[0]["arms"]["historical"]

        with self.assertRaisesRegex(ValueError, "Incomplete"):
            analysis.validate(records, plan)

        records, plan = report_fixture()
        plan["dry_run"] = True
        calculated = analysis.calculate(records, plan)
        self.assertTrue(all(row["difference_ci_low_pp"] is None for row in calculated["comparisons"]))

    def test_report_exports_tables_and_escapes_values(self):
        records, plan = report_fixture()
        plan["dry_run"] = True
        calculated = analysis.calculate(records, plan)
        summary = {"status": "software_validation", "original_entries": 2051, "selected_entries": 4,
                   "paired_entries": 4, "historical_states": 1}
        text = document.create(summary, calculated, plan)

        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            export.write(root / "publication", calculated, text)
            self.assertIn("SOFTWARE VALIDATION ONLY", (root / "report.html").read_text())
            self.assertIn("50.00", (root / "publication/tables.tex").read_text())
            self.assertTrue((root / "publication/comparisons.csv").is_file())
            self.assertFalse(list(root.rglob("*.tmp")))


if __name__ == "__main__":
    unittest.main()
