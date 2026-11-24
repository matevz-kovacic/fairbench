"""Retain shared inputs and results while releasing only Exomiser resources."""

import io
import tempfile
import unittest
from datetime import date
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from rich.console import Console
from common import files
from common.data import CommonData
from patients.novelty.classification import classify
from common.progress import Reporter
from measurements import Measurement, planning, storage
from . import coordinator


class CoordinatorTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()
        self.data = self.root / "data"
        self.results = self.root / "results"
        self.settings = {"study_date": date(2026, 10, 23), "data_root": self.data,
                         "common": {}, "cache_manifest": None}
        context = patch.object(coordinator.configuration, "read_settings", return_value=self.settings)
        context.start()
        self.addCleanup(context.stop)
        context = patch.object(coordinator, "Reporter", side_effect=lambda directory: Reporter(directory, console=Console(file=io.StringIO())))
        context.start()
        self.addCleanup(context.stop)

    def resources(self):
        objects = {}
        directories = {"datasets": self.data / "exomiser" / "dataset_intervals",
                       "engine": self.data / "exomiser" / "engine",
                       "patients": self.data / "patients" / "2026-10-23",
                       "patient_references": self.data / "patients" / "references",
                       "prepared_patients": self.data / "patients" / "2026-10-23" / "prepared"}

        for name, directory in directories.items():
            manifest = directory / "manifest.json"
            files.write_json(manifest, {"releases": []} if name == "patients" else {})
            values = {"directory": directory, "manifest": manifest}
            objects[name] = values if name in ("datasets", "engine") else SimpleNamespace(**values)

        (directories["patients"] / "sources.zip").write_bytes(b"patient sources")
        (directories["patient_references"] / "reference.fa").write_bytes(b"reference genome")
        (directories["prepared_patients"] / "patient.vcf").write_bytes(b"patient input")

        return {"engine": objects["engine"], "datasets": objects["datasets"],
                "common": CommonData(self.data, objects["patients"], objects["patient_references"], objects["prepared_patients"])}

    def shared_files(self):
        return {path.relative_to(self.data): path.read_bytes()
                for path in (self.data / "patients").rglob("*") if path.is_file()}

    def measure(self, resources, study_date, directory, **options):
        case = {"patient_id": "p", "assembly": "hg38", "exclusion": "",
                "diseases": [], "novelty": classify({"diseases": []}, {}),
                "publication": {"date": "2020-02-01", "lower": "2020-02-01", "upper": "2020-02-01"}}
        plan = planning.build([case], [{"id": "s", "assembly": "hg38", "start_inclusive": "2020-01-01"}], study_date)
        handle = storage.initialize(directory, plan, {})
        storage.save(handle, Measurement(**plan["jobs"][0], correct_gene_rank=1, candidate_count=2, outcome="ranked",
                                         higher_score_count=0, tied_score_count=1), {})

        return storage.finish(handle)

    def test_success_keeps_shared_data_and_results_and_repeat_needs_no_initialization(self):
        resources = self.resources()
        shared = self.shared_files()

        with (patch.object(coordinator, "initialize", return_value=resources) as initialize,
              patch.object(coordinator.measurement, "run", side_effect=self.measure) as measure):
            first = coordinator.run(results_directory=self.results)
            recorded = first["results"].records.read_bytes()
            second = coordinator.run(results_directory=self.results)

        initialize.assert_called_once()
        measure.assert_called_once()
        self.assertEqual(second["results"].records.read_bytes(), recorded)
        self.assertFalse(any((self.data / "exomiser").iterdir()))
        self.assertEqual(self.shared_files(), shared)
        finalization = files.read_json(self.results / "finalization.json")
        self.assertTrue(finalization["complete"])
        self.assertEqual(set(finalization["released"]), {"engine", "datasets"})
        self.assertEqual(set(finalization["retained"]), {"patients", "patient_references", "prepared_patients"})
        self.assertEqual(set(files.read_json(self.results / "provenance.json")),
                         {"engine", "datasets", "patients", "patient_references", "prepared_patients"})
        self.assertEqual(files.read_json(self.results / "status.json")["phase"], "complete")

    def test_failed_measurement_preserves_resources_and_records_its_phase(self):
        resources = self.resources()
        error = RuntimeError("native failure")

        with (patch.object(coordinator, "initialize", return_value=resources),
              patch.object(coordinator.measurement, "run", side_effect=error)):
            with self.assertRaises(RuntimeError) as caught:
                coordinator.run(results_directory=self.results)

        self.assertIs(caught.exception, error)
        self.assertTrue(all((handle["directory"] if isinstance(handle, dict) else handle.directory).exists()
                            for handle in resources.values()))
        self.assertEqual(files.read_json(self.results / "status.json")["status"], "failed")
        self.assertFalse(files.read_json(self.results / "finalization.json")["complete"])

    def test_current_and_previous_results_inside_exomiser_data_are_retained(self):
        resources = self.resources()
        directory = self.data / "exomiser" / "2026-10-23" / "measurements"
        previous = self.data / "exomiser" / "previous-results" / "records.csv"
        previous.parent.mkdir(parents=True)
        previous.write_bytes(b"previous scientific results")

        with (patch.object(coordinator, "initialize", return_value=resources),
              patch.object(coordinator.measurement, "run", side_effect=self.measure)):
            completed = coordinator.run(results_directory=directory)["results"]

        storage.verify_complete(completed)
        self.assertEqual(previous.read_bytes(), b"previous scientific results")
        self.assertFalse(resources["engine"]["directory"].exists())
        self.assertFalse(resources["datasets"]["directory"].exists())

    def test_cleanup_failure_resumes_from_results_without_recreating_data(self):
        resources = self.resources()
        shared = self.shared_files()

        with (patch.object(coordinator, "initialize", return_value=resources),
              patch.object(coordinator.measurement, "run", side_effect=self.measure),
              patch.object(coordinator.dataset_intervals, "finalize", side_effect=OSError("locked file"))):
            with self.assertRaisesRegex(OSError, "locked file"):
                coordinator.run(results_directory=self.results)

        self.assertFalse(resources["engine"]["directory"].exists())
        self.assertTrue(resources["datasets"]["directory"].exists())

        with (patch.object(coordinator, "initialize", side_effect=AssertionError("must not acquire again")),
              patch.object(coordinator.measurement, "run", side_effect=AssertionError("must not measure again"))):
            coordinator.run(results_directory=self.results)

        self.assertFalse(any((self.data / "exomiser").iterdir()))
        self.assertEqual(self.shared_files(), shared)

    def test_shared_handle_is_passed_to_the_measurement_resources(self):
        shared = object()

        with (patch.object(coordinator.dataset_intervals, "initialize", return_value={}),
              patch.object(coordinator.exomiser_engine, "initialize", return_value={}),
              patch.object(coordinator.common_data, "load", return_value=shared) as initialize):
            resources = coordinator.initialize(self.settings)

        self.assertEqual(initialize.call_args.args, (self.settings["study_date"], self.data, self.settings["common"]))
        self.assertIs(resources["common"], shared)

    def test_shared_initialization_failure_prevents_measurement(self):
        with (patch.object(coordinator.dataset_intervals, "initialize") as datasets,
              patch.object(coordinator.exomiser_engine, "initialize") as engine,
              patch.object(coordinator.common_data, "load", side_effect=ValueError("checksum")),
              patch.object(coordinator.measurement, "run") as measure):
            with self.assertRaisesRegex(ValueError, "checksum"):
                coordinator.run(results_directory=self.results)

        measure.assert_not_called()
        datasets.assert_not_called()
        engine.assert_not_called()
