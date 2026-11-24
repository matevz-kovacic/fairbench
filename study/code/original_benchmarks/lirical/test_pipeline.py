"""
Unit: original_benchmarks.lirical.test_pipeline
Layer: Validation
Purpose: Exercise temporal, native-format, rank, report and cleanup boundaries.
Contract: Small deterministic fixtures; no main experiment data or public network.
"""

import hashlib
import tempfile
import threading
import unittest
from collections import Counter
from datetime import date
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from common.hpo.models import Ontology
from original_benchmarks.lirical import acquisition, dataset_intervals, dataset_normalization, planning
from original_benchmarks.lirical.dataset_normalization import annotations, ontology
from original_benchmarks.lirical.measurement import _query, _validate_native_rank
from original_benchmarks.lirical.measurement.ranking import rank, success
from original_benchmarks.lirical.patients.dating import reviewed
from original_benchmarks.lirical.reporting import analysis


class NativeRankTest(unittest.TestCase):
    def test_native_rank_type_is_checked_before_bound_comparisons(self):
        for value in (None, True, "1", 1.5):
            with self.assertRaisesRegex(ValueError, "integer"):
                _validate_native_rank({"present": True, "best": 1, "worst": 2, "native_rank": value})

        _validate_native_rank({"present": True, "best": 1, "worst": 2, "native_rank": 2})


class TemporaryTest(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.directory = Path(directory.name)


class AcquisitionTest(TemporaryTest):
    def _server(self):
        payload = b"verified original benchmark artifact\n"
        requests = []

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):
                requests.append(self.path)
                self.send_response(200)
                self.send_header("Content-Length", str(len(payload)))
                self.end_headers()
                self.wfile.write(payload)

            def log_message(self, *arguments):
                pass

        server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(server.server_close)
        self.addCleanup(thread.join)
        self.addCleanup(server.shutdown)

        return {"url": "http://127.0.0.1:" + str(server.server_port) + "/artifact", "bytes": len(payload),
                "sha256": hashlib.sha256(payload).hexdigest()}, requests

    def test_real_verified_download_is_reused_without_second_http_request(self):
        specification, requests = self._server()
        destination = self.directory / "artifact"
        first = acquisition.obtain(specification, destination)
        changed = first.stat().st_mtime_ns
        second = acquisition.obtain(specification, destination)
        self.assertEqual(second.stat().st_mtime_ns, changed)
        self.assertEqual(len(requests), 1)
        self.assertFalse(any(path.name.endswith(".tmp") for path in self.directory.iterdir()))

    def test_real_checksum_failure_removes_unpublishable_payload(self):
        specification, requests = self._server()
        specification["sha256"] = "0" * 64
        destination = self.directory / "artifact"

        with self.assertRaises(ValueError):
            acquisition.obtain(specification, destination)

        self.assertFalse(destination.exists())
        self.assertFalse(any(path.name.endswith(".tmp") for path in self.directory.iterdir()))
        self.assertEqual(len(requests), 1)

    def test_bad_git_object_never_publishes_and_removes_workspace(self):
        def download(url, path, **options):
            path.write_bytes(b"wrong")

            return path

        destination = self.directory / "archive"
        specification = {"url": "https://example.invalid/archive", "git_blob_sha1": "0" * 40, "bytes": 5}

        with patch.object(acquisition.http, "download_file", side_effect=download):
            with self.assertRaisesRegex(ValueError, "pinned Git"):
                acquisition.obtain(specification, destination)

        self.assertFalse(destination.exists())
        self.assertEqual(list(self.directory.iterdir()), [])

    def test_workspace_removed_after_interruption(self):
        with self.assertRaises(KeyboardInterrupt):
            with acquisition.workspace(self.directory, "owned-") as work:
                (work / "partial").write_bytes(b"temporary")
                raise KeyboardInterrupt()

        self.assertEqual(list(self.directory.iterdir()), [])

    def test_normalization_owner_cleans_after_consumer_failure(self):
        raw = {"ontology": b"[Term]\nid: HP:0000001\nname: All\n",
               "annotations": b"OMIM:1\tdisorder\t\tHP:0000001\tPMID:1\tTAS\t\t\t\t\tP\tHPO"}
        reporter = SimpleNamespace(update=lambda *args, **options: None)

        with patch.object(dataset_normalization, "_inputs", return_value=(raw, {}, "2022-10-05")):
            with self.assertRaisesRegex(RuntimeError, "consumer failed"):
                with dataset_normalization.prepared(None, None, None, reporter) as snapshot:
                    directory = snapshot.directory
                    self.assertTrue((directory / "phenotype.hpoa").exists())
                    raise RuntimeError("consumer failed")

        self.assertFalse(directory.exists())


class AnnotationTest(TemporaryTest):
    def setUp(self):
        super().setUp()
        self.graph = Ontology({"HP:0000001": (), "HP:0000118": ("HP:0000001",), "HP:0000002": ("HP:0000118",)},
                              {"HP:0999999": "HP:0000002"}, frozenset(), "test", {})

    def test_legacy_aspect_synonym_and_negation_do_not_shift_columns(self):
        fields = ["MIM", "100001", "A disorder", "NOT", "HP:0000002", "PMID:12", "TAS", "", "rare", "", "O", "old synonym", "2010.01.01", "HPO"]
        output = self.directory / "annotations.hpoa"
        report = annotations.write("\t".join(fields).encode(), self.graph, output, legacy=True)
        row = output.read_text().splitlines()[1].split("\t")
        self.assertEqual(len(row), 12)
        self.assertEqual(row[0], "OMIM:100001")
        self.assertEqual(row[2], "NOT")
        self.assertEqual(row[7], "5%")
        self.assertEqual(row[9], "")
        self.assertEqual(row[10], "P")
        self.assertEqual(row[11], "HPO[2010-01-01]")
        self.assertEqual(report["qualifiers"], {"NOT": 1})

    def test_alias_resolution_never_imports_missing_terms(self):
        rows = [["OMIM:1", "disorder", "", term, "PMID:1", "TAS", "", "1/2", "", "", "P", "HPO:curator"]
                for term in ("HP:0999999", "HP:0888888")]
        path = self.directory / "annotations.hpoa"
        report = annotations.write("\n".join("\t".join(row) for row in rows).encode(), self.graph, path, legacy=False)
        self.assertIn("HP:0000002", path.read_text())
        self.assertEqual(report["excluded_terms"], {"HP:0888888": 1})
        self.assertEqual(report["rows"], 1)

    def test_malformed_legacy_layout_is_rejected(self):
        with self.assertRaisesRegex(ValueError, "field count"):
            annotations.write(b"OMIM\t1\tbad", self.graph, self.directory / "bad", legacy=True)

    def test_earliest_twelve_column_layout_has_no_frequency_or_onset(self):
        fields = ["MIM", "100001", "A disorder", "", "HP:0000002", "OMIM:100001", "IEA", "", "O", "synonym", "2008.10.22", "HPO"]
        output = self.directory / "annotations.hpoa"
        report = annotations.write("\t".join(fields).encode(), self.graph, output, legacy=True)
        row = output.read_text().splitlines()[1].split("\t")
        self.assertEqual(row[6:10], ["", "", "", ""])
        self.assertEqual(row[10], "P")
        self.assertEqual(report["source_layouts"], {"legacy12_without_onset_or_frequency": 1})

    def test_query_preserves_negation_and_records_missing_terms(self):
        result = _query({"patient_id": "one", "terms": ["HP:0000002", "HP:0888888"], "negative_terms": ["HP:0999999"]}, self.graph)
        self.assertEqual(result["negative_terms"], ["HP:0000002"])
        self.assertEqual(result["unavailable_terms"], ["HP:0888888"])
        self.assertEqual(result["contradictory_terms"], ["HP:0000002"])

    def test_frequency_cases_and_native_default_are_accounted(self):
        counters = {key: Counter() for key in ("frequency_conversions", "defaulted_frequencies")}
        self.assertEqual(annotations.frequency("20-40%", counters), "30.0%")
        self.assertEqual(annotations.frequency("3 of 4", counters), "3/4")
        self.assertEqual(annotations.frequency("HP:0040281", counters), "HP:0040281")
        self.assertEqual(annotations.frequency("unknown", counters), "")
        self.assertEqual(counters["defaulted_frequencies"], {"unknown": 1})

    def test_empty_embedded_owl_alias_is_removed_without_removing_other_axioms(self):
        header = 'owl-axioms: Ontology(\\nAnnotationAssertion(<http://www.geneontology.org/formats/oboInOwl#hasAlternativeId> <http://purl.obolibrary.org/obo/HP_0000001> \\"\\")\\n)\n'
        raw = (header + "[Term]\nid: HP:0000001\nname: All\n").encode()
        path = self.directory / "hp.obo"
        graph, report = ontology.read(raw, path, "2017-02-24")
        self.assertEqual(set(graph.parents), {"HP:0000001"})
        self.assertNotIn("hasAlternativeId", path.read_text())
        self.assertIn("owl-axioms: Ontology", path.read_text())
        self.assertEqual(report["repairs"][0]["kind"], "empty_owl_alternate_identifier")

    def test_self_alias_does_not_erase_a_primary_native_term(self):
        raw = b"[Term]\nid: HP:0000001\nname: All\nalt_id: HP:0000001\n"
        path = self.directory / "hp.obo"
        graph, report = ontology.read(raw, path, "2010-04-30")
        self.assertEqual(set(graph.parents), {"HP:0000001"})
        self.assertNotIn("alt_id:", path.read_text())
        self.assertEqual(report["repairs"][0]["kind"], "self_alias")

    def test_placeholder_alias_and_subset_syntax_do_not_change_graph(self):
        raw = b'subsetdef: Secondary consequence "Description"\n[Term]\nid: HP:0000001\nname: All\nalt_id: ID:0000000\nsubset: Secondary consequence\n'
        path = self.directory / "hp.obo"
        graph, report = ontology.read(raw, path, "2009-05-31")
        self.assertEqual(set(graph.parents), {"HP:0000001"})
        self.assertNotIn("ID:0000000", path.read_text())
        self.assertIn("subset: Secondary_consequence", path.read_text())
        self.assertEqual({row["kind"] for row in report["repairs"]}, {"subset_identifier_spaces", "invalid_alternate_identifier"})

    def test_legacy_latin1_is_recorded_and_modern_invalid_utf8_is_rejected(self):
        text, encoding = annotations._text(b"disease Stra\xdfe", True)
        self.assertEqual(text, "disease Straße")
        self.assertEqual(encoding, "iso-8859-1 legacy fallback")

        with self.assertRaises(UnicodeDecodeError):
            annotations._text(b"bad \xdf", False)


def catalogue():
    return [{"kind": kind, "path": kind + day, "url": "https://example.invalid/" + kind + day,
             "date": day, "date_basis": "exact", "git_blob_sha1": "identity"}
            for day in ("2010-01-01", "2011-01-01") for kind in ("ontology", "annotations")]


def patient():
    return {"terms": ["HP:0000002"], "source_identifier_repeated": False, "gene_identity_issue": None,
            "date_exclusion": None, "publication": {"lower": "2010-02-01", "upper": "2010-02-01"}}


class PlanningTest(unittest.TestCase):
    def test_strictly_before_excludes_equal_day(self):
        self.assertIsNone(dataset_intervals.select(catalogue(), "2010-01-01"))
        state = dataset_intervals.select(catalogue(), "2011-01-01")
        self.assertEqual({item["date"] for item in state["components"].values()}, {"2010-01-01"})

    def test_missing_whole_component_has_no_state(self):
        self.assertIsNone(dataset_intervals.select([row for row in catalogue() if row["kind"] == "ontology"], "2012-01-01"))

    def test_month_only_archive_age_is_conservative(self):
        item = {"date": "2010-01-31", "date_basis": "Conservative end of archive month; same-day use excluded"}
        self.assertEqual(planning._age_date(item), "2010-01-01")

    def test_range_crossing_state_boundary_is_excluded(self):
        case = patient()
        case["publication"] = {"lower": "2010-12-31", "upper": "2011-01-02"}
        self.assertEqual(planning.plan(case, catalogue(), date(2026, 1, 1))["exclusion"], "publication_range_spans_snapshot_boundary")

    def test_original_contradiction_is_predefined_exclusion(self):
        case = patient() | {"contradictory_terms": ["HP:0000002"]}
        self.assertEqual(planning.plan(case, catalogue(), date(2026, 1, 1))["exclusion"], "contradictory_original_phenotypes")

    def test_unresolved_metadata_never_supplies_an_invented_date(self):
        publication, basis, exclusion = reviewed({"source_publication": {"requires_verification": True}}, None)
        self.assertIsNone(publication)
        self.assertIsNotNone(exclusion)

    def test_gene_and_association_novelty_are_distinct(self):
        cases = [{"patient_id": str(i), "pmid": str(i), "doi": None, "date_exclusion": None, "gene_identity_issue": None,
                  "gene_id": "100", "disease_id": disease, "publication": {"lower": day, "upper": day}}
                 for i, disease, day in ((1, "OMIM:1", "2010-01-01"), (2, "OMIM:2", "2011-01-01"), (3, "OMIM:2", "2012-01-01"))]
        planning._strata(cases)
        self.assertEqual([row["stratum"] for row in cases], ["new_disease_gene", "new_association_in_known_gene", "established_association"])


class RankingTest(unittest.TestCase):
    def test_missing_target_remains_failure(self):
        result = rank({"OMIM:1": 0.5}, "OMIM:2")
        self.assertEqual(result["candidate_count"], 1)
        self.assertFalse(result["present"])
        self.assertEqual(success(result, 10), 0)

    def test_exact_native_ties_have_explicit_bounds(self):
        result = rank({"OMIM:1": 0.5, "OMIM:2": 0.5, "OMIM:3": 0.4}, "OMIM:2")
        self.assertEqual((result["best"], result["worst"], result["rank"]), (1, 2, 2))
        self.assertEqual(success(result, 1), 0.5)
        self.assertEqual(success(result, 1, "best"), 1)
        self.assertEqual(success(result, 1, "worst"), 0)

    def test_close_but_distinct_posteriors_are_not_collapsed(self):
        result = rank({"OMIM:1": 1e-15, "OMIM:2": 2e-15}, "OMIM:1")
        self.assertEqual(result["best"], 2)
        self.assertEqual(result["tie_count"], 1)

    def test_nonfinite_native_score_fails(self):
        with self.assertRaisesRegex(ValueError, "Nonfinite"):
            rank({"OMIM:1": float("nan")}, "OMIM:1")

    def test_report_rejects_a_missing_historical_arm(self):
        row = {"patient_id": "one", "exclusion": None, "arms": {"rebuilt_reference": {}}, "software_test_only": False}
        plan = {"dry_run": False, "jobs": [{"patient": {"patient_id": "one"}, "exclusion": None}]}

        with self.assertRaisesRegex(ValueError, "Incomplete"):
            analysis.validate([row], plan)


if __name__ == "__main__":
    unittest.main()
