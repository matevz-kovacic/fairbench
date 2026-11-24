"""Reference immutability, temporal boundaries and mode isolation regressions."""

import copy
import importlib
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from common import files
from original_benchmarks import checkpoints, fidelity, temporal
from original_benchmarks.lirical.configuration import read_settings
from original_benchmarks.lirical.models import Resource


class CheckpointTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()
        self.settings = read_settings(data_root=self.root / "data", results_directory=self.root / "results", reference_only=True)
        self.study = SimpleNamespace(directory=self.settings.directories.results)
        self.study.directory.mkdir()
        (self.study.directory / "implementation.zip").write_bytes(b"fixture implementation")
        self.case = {"patient_id": "case", "terms": ["HP:0000002"], "publication": {"lower": "2016-01-01", "upper": "2016-01-01"}}
        state = {"id": "history", "components": {"ontology": {"date": "2015-12-31"}}}
        self.job = {"patient": self.case, "exclusion": None, "state": state}
        documents = {"engine": {"jar": "original/location.jar", "java": "fixed runtime", "artifact": {"sha256": "a" * 64}},
                     "patients": {"cases": [self.case]}, "reference": {"pinned": "reference"},
                     "datasets": {"components": [state]}, "plan": {"jobs": [self.job], "dry_run": False}}
        resources = {}

        for name, value in documents.items():
            path = self.settings.directories.system / name / "manifest.json"
            files.write_json(path, value)
            resources[name] = Resource(path.parent, path)

        self.resources = SimpleNamespace(**resources)
        (self.resources.patients.directory / "source.archive").write_bytes(b"exact original patient archive")
        self.records = {"case": {"patient_id": "case", "exclusion": None, "software_test_only": False,
                                 "arms": {"rebuilt_reference": {"rank": 2}}}}
        self.historical = read_settings(data_root=self.root / "data", results_directory=self.root / "results", fairbench_only=True)

    def capture(self):
        checkpoints.capture("lirical", self.resources, self.settings, self.study, self.records)

    def test_reference_remains_immutable_when_restored_and_measured(self):
        self.capture()
        identities = {path.name: files.digest(path) for path in self.study.directory.iterdir() if path.is_file()}
        baseline = checkpoints.read("lirical", self.historical)
        child = SimpleNamespace(directory=self.historical.directories.results)
        records = checkpoints.reuse(baseline, child)
        records["case"]["arms"]["historical"] = {"rank": None}
        restored = checkpoints.restore(baseline, "patients", self.historical, child, Resource)
        self.assertEqual(files.read_json(restored.manifest)["cases"], [self.case])
        self.assertEqual(files.digest(child.directory / checkpoints.EVIDENCE), baseline["evidence_sha256"])
        self.assertNotIn("historical", baseline["records"][0]["arms"])
        self.assertEqual(identities, {path.name: files.digest(path) for path in self.study.directory.iterdir() if path.is_file()})

    def test_modified_records_and_evidence_are_rejected(self):
        self.capture()
        path = self.study.directory / checkpoints.DOCUMENT
        original = path.read_bytes()
        document = files.read_json(path)
        document["records"][0]["arms"]["rebuilt_reference"]["rank"] = 1
        files.write_json(path, document)

        with self.assertRaisesRegex(ValueError, "identity changed"):
            checkpoints.read("lirical", self.historical)

        path.write_bytes(original)
        (self.study.directory / checkpoints.EVIDENCE).write_bytes(b"changed patient archive")

        with self.assertRaisesRegex(ValueError, "evidence changed"):
            checkpoints.read("lirical", self.historical)

    def test_study_date_catalogue_and_scoring_contract_are_fixed(self):
        self.capture()

        with self.assertRaisesRegex(ValueError, "study cutoff"):
            checkpoints.read("lirical", replace(self.historical, study_date=self.historical.study_date.replace(year=2025)))

        catalogue = self.root / "changed.json"
        catalogue.write_text("{}")

        with self.assertRaisesRegex(ValueError, "Catalogue changed"):
            checkpoints.read("lirical", replace(self.historical, catalogue=catalogue))

        path = self.study.directory / checkpoints.DOCUMENT
        value = files.read_json(path)
        value["scoring_contract"] = {}
        files.write_json(path, value)
        files.write_json(self.study.directory / checkpoints.MARKER, {"sha256": files.digest(path)})

        with self.assertRaisesRegex(ValueError, "Scoring implementation"):
            checkpoints.read("lirical", self.historical)

    def test_different_selection_and_validation_mode_are_rejected(self):
        self.capture()

        with self.assertRaisesRegex(ValueError, "patient selection"):
            checkpoints.read("lirical", replace(self.historical, patient_ids=("other",)))

        with self.assertRaisesRegex(ValueError, "validation mode"):
            checkpoints.read("lirical", replace(self.historical, dry_run=True))

    def test_engine_locations_can_change_but_executable_and_runtime_cannot(self):
        self.capture()
        baseline = checkpoints.read("lirical", self.historical)
        document = files.read_json(self.resources.engine.manifest)
        document["jar"] = "new/location.jar"
        files.write_json(self.resources.engine.manifest, document)
        checkpoints.verify_engine(baseline, self.resources.engine)
        document["java"] = "changed runtime"
        files.write_json(self.resources.engine.manifest, document)

        with self.assertRaisesRegex(ValueError, "Java runtime"):
            checkpoints.verify_engine(baseline, self.resources.engine)

    def test_incomplete_duplicate_or_historical_reference_is_not_published(self):
        for modification in ("missing", "duplicate", "historical"):
            with self.subTest(modification=modification):
                records = copy.deepcopy(self.records)

                if modification == "missing":
                    records.clear()

                elif modification == "duplicate":
                    records["another"] = records["case"]

                else:
                    records["case"]["arms"]["historical"] = {"rank": 1}

                with self.assertRaises(ValueError):
                    checkpoints.capture("lirical", self.resources, self.settings, self.study, records)

                self.assertFalse((self.study.directory / checkpoints.MARKER).exists())

    def test_restore_has_no_path_from_checkpoint_state_filename(self):
        self.capture()
        baseline = checkpoints.read("lirical", self.historical)
        baseline["states"]["../outside.json"] = {}

        with self.assertRaisesRegex(ValueError, "filename"):
            checkpoints.reuse(baseline, SimpleNamespace(directory=self.historical.directories.results))

        self.assertFalse((self.study.directory / "outside.json").exists())

    def test_state_filenames_are_portable_on_windows_and_linux(self):
        self.capture()
        original = checkpoints.read("lirical", self.historical)

        for name in ("../outside.json", "..\\outside.json", "C:outside.json"):
            document = copy.deepcopy(original)
            document["states"][name] = {}

            with self.assertRaisesRegex(ValueError, "filename"):
                checkpoints.reuse(document, SimpleNamespace(directory=self.historical.directories.results))

    def test_scoring_contract_refuses_missing_or_empty_components(self):
        source = self.root / "code"
        source.mkdir()
        (source / "metrics.py").write_text("# fixture")

        with patch.object(checkpoints, "__file__", str(source / "checkpoints.py")):
            for name in ("engine", "dataset_normalization", "measurement"):
                package = source / "system" / name
                package.mkdir(parents=True)

                with self.assertRaisesRegex(ValueError, "missing or empty"):
                    checkpoints._contract("system")

                (package / "__init__.py").write_text("# fixture")

            self.assertEqual(len(checkpoints._contract("system")), 4)

    def test_reference_checkpoint_retains_mismatch_evidence_but_forbids_its_rebuilt_arm(self):
        self.capture()
        document = files.read_json(self.study.directory / checkpoints.DOCUMENT)
        document["system"] = "phen2gene"
        row = document["records"][0]
        row.update(reference_check={"same_entire_ranking": False, "maximum_normalized_score_difference": 0.0},
                   exclusion="released_reference_replay_mismatch", arms={"released_reference": {"paper_rank": 2}})
        checkpoints._validate(document)
        row["arms"]["rebuilt_reference"] = {"paper_rank": 1}

        with self.assertRaisesRegex(ValueError, "inconsistent measurements"):
            checkpoints._validate(document)

    def test_new_reference_withdraws_child_completion_but_keeps_measurements(self):
        child = self.study.directory / "fairbench"
        files.write_json(child / "complete.json", {"status": "complete"})
        files.write_json(child / checkpoints.MARKER, {"sha256": "a" * 64})
        files.write_json(child / "summary.json", {"status": "complete", "paired_cases": 2})
        measured = child / "measurements.jsonl"
        measured.write_bytes(b"original measurements")
        checkpoints.invalidate_history(self.study.directory)
        self.assertFalse((child / "complete.json").exists())
        self.assertFalse((child / checkpoints.MARKER).exists())
        self.assertEqual(measured.read_bytes(), b"original measurements")
        self.assertEqual(files.read_json(child / "summary.json")["status"], "stale_reference")
        self.assertEqual(files.read_json(child / "summary.json")["paired_cases"], 2)
        self.assertIn("stale", (child / "report.html").read_text())


class TemporalTests(unittest.TestCase):
    def test_date_issues_are_explicit(self):
        for value, reason in ((None, "publication_date_missing"),
                              ({"lower": "20160101", "upper": "20160101"}, "publication_date_invalid"),
                              ({"lower": "bad", "upper": "2016-01-01"}, "publication_date_invalid"),
                              ({"lower": "2016-01-02", "upper": "2016-01-01"}, "publication_interval_inverted")):
            self.assertEqual(temporal.publication_issue(value), reason)

    def test_same_day_component_and_changed_state_fail_before_scoring(self):
        state = {"id": "s", "components": {"ontology": {"date": "2016-01-01"}}}
        job = {"patient": {"publication": {"lower": "2016-01-01", "upper": "2016-01-02"}}, "state": state, "exclusion": None}

        with self.assertRaisesRegex(ValueError, "at or after"):
            temporal.require_prepublication(state, [job])

        state["components"]["ontology"]["date"] = "2015-12-31"
        temporal.require_prepublication(state, [job])
        changed = copy.deepcopy(state)
        changed["components"]["ontology"]["date"] = "2015-12-30"

        with self.assertRaisesRegex(ValueError, "frozen plan"):
            temporal.require_prepublication(changed, [job])

    def test_phen2gene_requires_both_bundle_and_profile_dates(self):
        state = {"bundle": {"commit_date": "2014-01-01"}, "profiles": {"date": "2016-01-01"}}
        job = {"publication": {"lower": "2016-01-01", "upper": "2016-01-01"}, "state": state, "exclusion": None}

        with self.assertRaisesRegex(ValueError, "at or after"):
            temporal.require_prepublication(state, [job])


class ModeTests(unittest.TestCase):
    def test_each_reference_execution_invalidates_historical_completion(self):
        for system in ("lirical", "phen2gene", "phen2disease"):
            configuration = importlib.import_module("original_benchmarks." + system + ".configuration")
            execution = importlib.import_module("original_benchmarks." + system + ".execution")

            with tempfile.TemporaryDirectory() as temporary:
                root = Path(temporary)
                settings = configuration.read_settings(data_root=root / "data", results_directory=root / "results", reference_only=True)
                child = settings.directories.results / "fairbench"
                files.write_json(child / "complete.json", {"status": "complete"})

                with execution.open(settings):
                    self.assertFalse((child / "complete.json").exists())
                    self.assertEqual(files.read_json(child / "stale.json")["reason"], "reference_run_restarted")

    def test_dry_run_and_historical_results_are_physically_separate(self):
        for system in ("lirical", "phen2gene", "phen2disease"):
            module = importlib.import_module("original_benchmarks." + system + ".configuration")
            normal = module.read_settings()
            dry = module.read_settings(dry_run=True)
            historical = module.read_settings(fairbench_only=True)
            self.assertEqual(dry.directories.results, normal.directories.results / "dry-run")
            self.assertEqual(dry.directories.system, normal.directories.system / "dry-run")
            self.assertEqual(historical.directories.results, normal.directories.results / "fairbench")

            with self.assertRaisesRegex(ValueError, "not both"):
                module.read_settings(reference_only=True, fairbench_only=True)

    def test_no_system_claims_paper_correction_just_because_it_ran(self):
        with tempfile.TemporaryDirectory() as temporary:
            for system in ("lirical", "phen2gene", "phen2disease"):
                result = fidelity.assess(system, [], Path(temporary))
                self.assertFalse(result["paper_accuracy_correction_supported"])
                self.assertFalse(result["full_information_fairbench_certified"])
                self.assertTrue(result["blockers"])


if __name__ == "__main__":
    unittest.main()
