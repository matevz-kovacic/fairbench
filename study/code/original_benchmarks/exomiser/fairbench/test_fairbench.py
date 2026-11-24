"""Temporal selection, unchanged scoring, evidence binding and failure cleanup."""

from dataclasses import replace
from contextlib import contextmanager
from datetime import date
from email.message import Message
import hashlib
import io
import json
from pathlib import Path
from types import SimpleNamespace
import tempfile
import unittest
import zipfile
from unittest.mock import Mock, patch

from common import files
from original_benchmarks.exomiser.configuration import read_settings
from original_benchmarks.exomiser.engine import native, projection
from original_benchmarks.exomiser import dataset_intervals
from original_benchmarks.exomiser.fairbench import baseline, coordinator, downloads, measurement, planning, reporting, snapshots


def case(identifier="case", lower="2020-06-01", upper="2020-06-01"):
    return {"patient_id": identifier, "input_sha256": "original", "pmids": ["123"],
            "source_publication": {"lower": lower, "upper": upper}, "references": [],
            "genes": [{"symbol": "CAUSAL", "valueId": "ENSG1"}]}


def catalogue():
    return {"historical": [{"component": kind, "release": release, "available_by": published,
                            "url": "https://example.org/" + release + "_" + kind + ".zip"}
                           for kind in ("hg19", "phenotype")
                           for release, published in (("1902", "2019-02-28"), ("2006", "2020-06-01"))]}


def projected(path, genes):
    raw = json.dumps(genes).encode()
    projection.project(io.BytesIO(raw), path)

    return hashlib.sha256(raw).hexdigest()


class SelectionTest(unittest.TestCase):
    def plan(self, cases, original=None, resources=None):
        records = original if original is not None else {row["patient_id"]: {"all_gene_scores_and_ranks_match": True} for row in cases}
        settings = replace(read_settings(), study_date=date(2021, 1, 1))

        return planning.build({"cases": cases, "comparisons": records}, resources or catalogue(), settings)

    def test_same_day_release_is_excluded(self):
        plan = self.plan([case()])
        self.assertEqual(plan["jobs"][0]["state"]["genome"]["release"], "1902")
        self.assertEqual(plan["jobs"][0]["state"]["phenotype"]["release"], "1902")

    def test_uncertain_date_crossing_release_is_not_assigned_arbitrarily(self):
        plan = self.plan([case(lower="2020-05-01", upper="2020-07-01")])
        self.assertEqual(plan["exclusions"], {"date_range_crosses_snapshot_availability": 1})

    def test_reproduction_mismatch_is_excluded_before_historical_scoring(self):
        plan = self.plan([case()], {"case": {"all_gene_scores_and_ranks_match": False}})
        self.assertEqual(plan["eligible_cases"], 0)
        self.assertEqual(plan["decisions"][0]["exclusion"], "original_reproduction_discrepancy")

    def test_no_original_replay_cannot_enter_temporal_comparison(self):
        plan = self.plan([case()], {})
        self.assertEqual(plan["exclusions"], {"original_case_not_replayed": 1})

    def test_known_prior_report_and_reanalysis_flags_are_excluded(self):
        first = {**case("first"), "review": {"status": "known_report_before_available_archives"}}
        second = {**case("second"), "references": [{"description": "Reanalysis of an unsolved case"}]}
        plan = self.plan([first, second])
        self.assertEqual(plan["eligible_cases"], 0)
        self.assertEqual(plan["exclusions"]["prior_case_identity_requires_review"], 1)

    def test_catalogue_access_decision_is_not_overridden(self):
        resources = catalogue()

        for row in resources["historical"]:
            if row["release"] == "2006":
                row["accessible"] = False

        plan = self.plan([case(lower="2020-07-01", upper="2020-07-01")], resources=resources)
        self.assertEqual(plan["jobs"][0]["state"]["genome"]["release"], "1902")
        self.assertEqual(plan["jobs"][0]["state"]["phenotype"]["release"], "1902")
        self.assertFalse(resources["historical"][1]["accessible"])

    def test_invalid_dates_are_recorded_before_snapshot_selection(self):
        for value in ("2020-02-30", "nonsense", "20200601", "2020-W23-1", 20200601):
            with self.subTest(value=value):
                plan = self.plan([case(lower=value)])
                self.assertEqual(plan["exclusions"], {"publication_date_invalid": 1})
                self.assertIsNone(plan["decisions"][0]["phenotype_release"])

    def test_missing_dates_remain_distinct_from_invalid_dates(self):
        for value in (None, ""):
            with self.subTest(value=value):
                self.assertEqual(self.plan([case(lower=value)])["exclusions"], {"source_date_unresolved": 1})

    def test_inverted_interval_is_distinct_from_cutoff_violation(self):
        inverted = self.plan([case(lower="2020-08-01", upper="2020-07-01")])
        outside = self.plan([case(lower="2022-01-01", upper="2022-01-01")])
        self.assertEqual(inverted["exclusions"], {"publication_interval_inverted": 1})
        self.assertEqual(outside["exclusions"], {"publication_outside_study_cutoff": 1})


class ScoringTest(unittest.TestCase):
    def test_original_worst_tie_rounding_is_used_in_historical_arm(self):
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "scores.json"
            digest = projected(path, [
                {"geneIdentifier": {"geneId": "ENSG1"}, "geneSymbol": "CAUSAL", "combinedScore": 0.90001},
                {"geneIdentifier": {"geneId": "ENSG2"}, "geneSymbol": "OTHER", "combinedScore": 0.90002}])
            job = {"patient": case(), "original": {"published_rank": 1, "native_rank": 1,
                   "published_candidates": 2, "native_output_sha256": "original"},
                   "publication_lower": "2020-06-01", "publication_upper": "2020-06-01",
                   "state": {"id": "state", "genome": {"release": "1902", "available_by": "2019-02-28"},
                             "phenotype": {"release": "1902", "available_by": "2019-02-28"}}}
            row = measurement.record(job, path)
            self.assertEqual(row["native_output_sha256"], digest)
            self.assertNotEqual(row["native_output_sha256"], files.digest(path))
            self.assertEqual(row["fairbench_rank"], 2)
            summary = reporting.summarize([row])
            self.assertEqual(summary[0]["inflation_percentage_points"], 100)
            self.assertEqual(summary[1]["inflation_percentage_points"], 0)

    def test_compact_output_without_a_valid_capture_receipt_is_rejected(self):
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "scores.json"

            for receipt in (None, {}, {"sha256": "invalid"}, {"sha256": 5}):
                with self.subTest(receipt=receipt):
                    files.write_json(path, {"genes": [], "native_output": receipt})

                    with self.assertRaisesRegex(ValueError, "capture receipt"):
                        measurement.record({}, path)

    def test_missing_gene_counts_as_failure_and_denominator_stays_paired(self):
        rows = [{"patient_id": "a", "original_rank": 1, "fairbench_rank": None},
                {"patient_id": "b", "original_rank": None, "fairbench_rank": 1}]
        result = reporting.summarize(rows)[0]
        self.assertEqual(result["cases"], 2)
        self.assertEqual(result["original_accuracy_percent"], 50)
        self.assertEqual(result["fairbench_accuracy_percent"], 50)
        self.assertEqual(result["later_knowledge_gain"], 1)
        self.assertEqual(result["later_knowledge_loss"], 1)

    def test_original_property_configuration_is_unchanged(self):
        text = native.configuration({"data_directory": "/data/genome", "phenotype_directory": "/data/phenotype"})
        self.assertIn("exomiser.hg19.data-version=2406\n", text)
        self.assertNotIn("transcript-source", text)
        self.assertEqual(native.configuration({"normalized_properties": "historical=true\n"}), "historical=true\nspring.cache.type=none\n")

    def test_empty_table_is_rejected_without_replacing_an_existing_artifact(self):
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "table.tsv"
            path.write_text("existing report", encoding="utf-8")

            with self.assertRaisesRegex(ValueError, "empty measurement table"):
                reporting._table(path, [])

            self.assertEqual(path.read_text(encoding="utf-8"), "existing report")


class SourceChecksumTest(unittest.TestCase):
    def test_repeated_source_hash_headers_are_preserved_and_used(self):
        headers = Message()
        headers.add_header("Content-Length", "9")
        headers.add_header("x-goog-hash", "crc32c=SXOwrw==")
        headers.add_header("x-goog-hash", "md5=1B2M2Y8AsgTpgAmY7PhCfg==")
        response = SimpleNamespace(status=200, headers=headers)
        context = Mock()
        context.__enter__ = Mock(return_value=response)
        context.__exit__ = Mock(return_value=False)
        component = {"url": "https://example.org/archive"}

        with patch.object(dataset_intervals.urllib.request, "urlopen", return_value=context):
            metadata = dataset_intervals.probe(component)

        specification = downloads.entity(component, metadata)
        self.assertEqual(specification["md5"], "d41d8cd98f00b204e9800998ecf8427e")
        self.assertEqual(specification["bytes"], 9)

    def test_absent_whole_entity_digest_uses_shared_sequential_transfer(self):
        self.assertIsNone(downloads.entity({"url": "https://example.org/archive"},
                                          {"accessible": True, "headers": {"Content-Length": "9"}}))

    def test_shared_archive_has_a_probe_in_each_states_evidence_without_redownload(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            component = {"release": "1902", "component": "hg19", "url": "https://example.org/archive",
                         "download_urls": ["https://example.org/archive"]}
            destination = root / "downloads" / hashlib.sha256(component["url"].encode()).hexdigest() / "1902_hg19.zip"
            destination.parent.mkdir(parents=True)
            destination.write_bytes(b"already verified payload")
            states = []

            for release in ("1902", "2006"):
                url = "https://example.org/" + release + "_phenotype.zip"
                phenotype = {"release": release, "component": "phenotype", "url": url, "download_urls": [url]}
                path = root / "downloads" / hashlib.sha256(url.encode()).hexdigest() / (release + "_phenotype.zip")
                path.parent.mkdir(parents=True)
                path.write_bytes(b"verified phenotype payload")
                states.append({"id": release, "genome": component, "phenotype": phenotype})

            with patch.object(downloads.dataset_intervals, "probe", return_value={"accessible": False, "probe_error": "offline"}) as probe, \
                 patch.object(downloads.transfers, "obtain") as transfer:
                for state in states:
                    downloads.acquire(state, root / "downloads", root / state["id"], Mock())
                    evidence = files.read_json(root / state["id"] / "1902_hg19.zip.source.json")
                    self.assertTrue(evidence["archive_reused"])
                    self.assertEqual(evidence["evidence_scope"], "current_server_response")
                    self.assertEqual(evidence["probe_error"], "offline")
                    self.assertIn("probed_utc", evidence)

                self.assertEqual(probe.call_count, 4)
                transfer.assert_not_called()

            self.assertEqual(destination.read_bytes(), b"already verified payload")


class CleanupTest(unittest.TestCase):
    def exercise(self, failure):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        root = Path(temporary.name).resolve()
        settings = read_settings(data_root=root / "data", results_directory=root / "results")
        study = SimpleNamespace(directory=settings.directories.results, reporter=Mock())
        state = {"id": "historical", "phenotype": {"release": "1902"}}
        engine = {"runtime": {"identity": {"java": "java"}, "jar": root / "engine.jar"}}

        def acquired(interval, engine, workspace, **options):
            (workspace["work"] / "native-data").write_text("disposable")

            return {}

        def normalized(original, engine, workspace):
            if failure == "normalize":
                raise ValueError("conversion failed")

            return {"data_directory": str(workspace["work"] / "native"), "artifacts": []}

        with patch.object(snapshots.acquisition_downloads, "acquire"), \
             patch.object(snapshots.acquisition, "acquire", side_effect=acquired), \
             patch.object(snapshots, "normalize", side_effect=normalized), \
             patch.object(snapshots.analysis, "properties", return_value="historical=true\n"), \
             patch.object(snapshots.shutil, "copytree", wraps=snapshots.shutil.copytree) as copy:
            if failure in ("report_copy", "measurement_and_copy"):
                copy.side_effect = OSError("copy failed")

            try:
                with snapshots.prepared(state, engine, settings, study):
                    if failure in ("measurement", "measurement_and_copy"):
                        raise ValueError("native failed")

            except (ValueError, OSError) as error:
                self.assertIsNotNone(failure)
                self.assertIn("failed", str(error))

                if failure == "measurement_and_copy":
                    self.assertEqual(str(error), "native failed")
                    self.assertTrue(any("copy failed" in note for note in error.__notes__))

        processing = settings.directories.system / "fairbench-processing"
        self.assertEqual(list((processing / "work").iterdir()), [])
        self.assertEqual(list((processing / "reports").iterdir()), [])
        if failure not in ("report_copy", "measurement_and_copy"):
            self.assertEqual(files.read_json(study.directory / "states/historical/cleanup.json")["status"], "removed")

    def test_cleanup_after_success(self):
        self.exercise(None)

    def test_cleanup_after_normalization_failure(self):
        self.exercise("normalize")

    def test_cleanup_after_native_failure(self):
        self.exercise("measurement")

    def test_report_copy_failure_still_removes_disposable_reports(self):
        self.exercise("report_copy")

    def test_report_copy_failure_does_not_replace_native_failure(self):
        self.exercise("measurement_and_copy")


class EvidenceAndPipelineTest(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()
        self.settings = read_settings(data_root=self.root / "data", results_directory=self.root / "results")
        self.directory = self.settings.directories.results
        self.directory.mkdir()
        self.specification = {**catalogue(), **{key: {} for key in ("software", "corpus", "released_results", "evaluation", "databases")}}
        specification = self.root / "catalogue.json"
        files.write_json(specification, self.specification)
        self.settings = replace(self.settings, catalogue=specification)
        raw = b'{"id":"original-patient"}'
        patient = {**case(), "file_name": "case.json", "input_sha256": hashlib.sha256(raw).hexdigest()}
        metadata = {"cases": [patient]}
        files.write_json(self.directory / "patients.json", metadata)

        with zipfile.ZipFile(self.directory / "evidence.zip", "w") as archive:
            archive.writestr("patients/manifest.json", json.dumps(metadata))
            archive.writestr("patients/inputs/case.json", raw)

        comparison = {"patient_id": "case", "input_sha256": patient["input_sha256"],
                      "all_gene_scores_and_ranks_match": True, "published_rank": 1, "native_rank": 1,
                      "published_candidates": 2, "native_output_sha256": "original-native"}
        (self.directory / "native-comparisons.jsonl").write_text(json.dumps(comparison) + "\n", encoding="utf-8")
        (self.directory / "implementation.zip").write_bytes(b"frozen original implementation fixture")
        files.write_json(self.directory / "invocation.json", {"catalogue": self.specification,
                         "implementation_archive": files.identity(self.directory / "implementation.zip")})
        files.write_json(self.directory / "summary.json", {"reproduction_status": "matched"})
        files.write_json(self.directory / "publication/manifest.json", {
            name: files.identity(self.directory / name) for name in ("evidence.zip", "native-comparisons.jsonl")})
        files.write_json(self.directory / "complete.json", {"status": "complete",
                         "summary_sha256": files.digest(self.directory / "summary.json"),
                         "publication_manifest_sha256": files.digest(self.directory / "publication/manifest.json")})

    def test_modified_original_evidence_is_rejected(self):
        (self.directory / "native-comparisons.jsonl").write_text("altered", encoding="utf-8")

        with self.assertRaisesRegex(ValueError, "evidence changed"):
            baseline.read(self.directory, self.specification)

    def test_modified_patient_metadata_is_rejected(self):
        files.write_json(self.directory / "patients.json", {"cases": []})

        with self.assertRaisesRegex(ValueError, "Patient metadata differs"):
            baseline.read(self.directory, self.specification)

    def test_wired_temporal_pipeline_preserves_original_and_cleans_acquired_data(self):
        identities = {str(path.relative_to(self.directory)): files.digest(path)
                      for path in self.directory.rglob("*") if path.is_file()}

        @contextmanager
        def prepared(state, engine, settings, study, **options):
            work = settings.directories.system / "fairbench-processing/work"
            work.mkdir(parents=True)
            yield {}, {"work": work}

        @contextmanager
        def evaluated(engine, patients, identifiers, directory, reporter, log):
            self.assertEqual((patients.directory / "inputs/case.json").read_bytes(), b'{"id":"original-patient"}')
            destination = directory / "scores.json"
            projected(destination, [
                {"geneIdentifier": {"geneId": "ENSG1"}, "geneSymbol": "CAUSAL", "combinedScore": 0.1},
                {"geneIdentifier": {"geneId": "ENSG2"}, "geneSymbol": "OTHER", "combinedScore": 0.9}])
            yield {"case": destination}, {}

        with patch.object(snapshots, "initialize", return_value={"runtime": {"identity": {"fixture": True}}}), \
             patch.object(snapshots, "prepared", side_effect=prepared), \
             patch.object(native, "evaluate", side_effect=evaluated):
            result = coordinator.run(self.settings)

        summary = files.read_json(result.manifest)
        self.assertEqual(summary["paired_cases"], 1)
        self.assertEqual(summary["paired_accuracy"][0]["inflation_percentage_points"], 100)
        self.assertEqual(files.read_json(result.directory / "complete.json")["status"], "complete")
        self.assertTrue((result.directory / "publication/eligibility.tsv").is_file())

        for name, checksum in identities.items():
            self.assertEqual(files.digest(self.directory / name), checksum)

        for name in ("fairbench-engine", "fairbench-processing", "fairbench-work"):
            self.assertFalse((self.settings.directories.system / name).exists())


if __name__ == "__main__":
    unittest.main()
