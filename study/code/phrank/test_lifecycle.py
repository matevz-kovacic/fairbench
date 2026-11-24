"""Exercise real result persistence and owner cleanup with synthetic measurements."""

import io
import os
import tempfile
import unittest
from datetime import date
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from rich.console import Console

from common import files
from common.data import CommonData
from common.progress import Reporter
from measurements import Measurement, planning, storage
from patients.novelty.classification import classify
from phrank import coordinator


class LifecycleTest(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()
        self.data = self.root / "data"
        self.results = self.root / "results"
        self.settings = {"study_date": date(2026, 10, 23), "data_root": self.data, "common": {}, "analysis": {}}
        self.resources = self.make_resources()

        for context in (patch.dict(os.environ, {"PYTHONHASHSEED": "0"}), patch.object(coordinator.configuration, "read_settings", return_value=self.settings),
                        patch.object(coordinator, "Reporter", side_effect=lambda path: Reporter(path, console=Console(file=io.StringIO())))):
            context.start()
            self.addCleanup(context.stop)

    def test_missing_preparation_prevents_system_acquisition(self):
        with (patch.object(coordinator.common_data, "load", side_effect=ValueError("common data not prepared")),
              patch.object(coordinator.dataset_intervals, "initialize") as datasets,
              patch.object(coordinator.engine, "initialize") as engine):
            with self.assertRaisesRegex(ValueError, "common data not prepared"):
                coordinator.initialize(self.settings)

        datasets.assert_not_called()
        engine.assert_not_called()

    def make_resources(self):
        handles = {}

        for name in ("engine", "datasets", "sources", "references", "patients"):
            owner = "phrank" if name in ("engine", "datasets") else "patients"
            directory = self.data / owner / name
            manifest = directory / "manifest.json"
            files.write_json(manifest, {"fixture": name})
            handles[name] = SimpleNamespace(directory=directory, manifest=manifest)

        (handles["patients"].directory / "case.vcf").write_text("shared patient input")
        exomiser = self.data / "exomiser" / "running.txt"
        exomiser.parent.mkdir()
        exomiser.write_text("running study")

        return {"engine": handles["engine"], "datasets": handles["datasets"],
                "common": CommonData(self.data, handles["sources"], handles["references"], handles["patients"])}

    def measure(self, resources, settings, directory, **options):
        patient = {"patient_id": "synthetic", "assembly": "hg38", "diseases": [],
                   "novelty": classify({"diseases": []}, {}), "publication": {"date": "2024-08-01",
                   "lower": "2024-08-01", "upper": "2024-08-01"}}
        plan = planning.build([patient], [{"id": "fixture", "assembly": "hg38", "start_inclusive": "2024-07-01"}], settings["study_date"])
        results = storage.initialize(directory, plan, {"fixture": True})
        storage.save(results, Measurement(**plan["jobs"][0], correct_gene_rank=1, candidate_count=3, outcome="ranked",
                                          higher_score_count=0, tied_score_count=1), {})

        return storage.finish(results)

    def test_completed_repeat_reuses_results_and_retains_other_owners(self):
        with patch.object(coordinator, "initialize", return_value=self.resources) as initialize, \
                patch.object(coordinator.measurement, "run", side_effect=self.measure) as measure:
            first = coordinator.run(results_directory=self.results)["results"]
            record = first.records.read_bytes()
            second = coordinator.run(results_directory=self.results)["results"]

        initialize.assert_called_once()
        measure.assert_called_once()
        self.assertEqual(second.records.read_bytes(), record)
        self.assertFalse(self.resources["engine"].directory.exists())
        self.assertFalse(self.resources["datasets"].directory.exists())
        self.assertEqual((self.data / "exomiser/running.txt").read_text(), "running study")
        self.assertEqual((self.resources["common"].patients.directory / "case.vcf").read_text(), "shared patient input")
        storage.verify_complete(second)

    def test_cleanup_failure_resumes_without_download_or_measurement(self):
        with patch.object(coordinator, "initialize", return_value=self.resources), \
                patch.object(coordinator.measurement, "run", side_effect=self.measure), \
                patch.object(coordinator.dataset_intervals, "finalize", side_effect=OSError("locked")):
            with self.assertRaisesRegex(OSError, "locked"):
                coordinator.run(results_directory=self.results)

        self.assertFalse(self.resources["engine"].directory.exists())
        self.assertTrue(self.resources["datasets"].directory.exists())

        with patch.object(coordinator, "initialize", side_effect=AssertionError("must reuse results")), \
                patch.object(coordinator.measurement, "run", side_effect=AssertionError("must reuse results")):
            coordinator.run(results_directory=self.results)

        self.assertFalse(self.resources["datasets"].directory.exists())

    def test_locked_status_does_not_interrupt_results_or_finalization(self):
        replace = Path.replace

        def publish(source, destination):
            if Path(destination).name == "status.json":
                raise PermissionError("status file locked")

            return replace(source, destination)

        with patch.object(coordinator, "initialize", return_value=self.resources), \
                patch.object(coordinator.measurement, "run", side_effect=self.measure) as measure, \
                patch.object(Path, "replace", publish):
            results = coordinator.run(results_directory=self.results)["results"]

        measure.assert_called_once()
        storage.verify_complete(results)
        self.assertFalse(self.resources["engine"].directory.exists())
        self.assertFalse(self.resources["datasets"].directory.exists())
        self.assertFalse((self.results / "status.json.tmp").exists())

    def test_interrupted_measurement_keeps_inputs_and_does_not_finalize(self):
        with patch.object(coordinator, "initialize", return_value=self.resources), \
                patch.object(coordinator.measurement, "run", side_effect=KeyboardInterrupt()):
            with self.assertRaises(KeyboardInterrupt):
                coordinator.run(results_directory=self.results)

        self.assertTrue(self.resources["engine"].directory.exists())
        self.assertTrue(self.resources["datasets"].directory.exists())
        self.assertFalse(files.read_json(self.results / "finalization.json")["complete"])
        self.assertEqual(files.read_json(self.results / "status.json")["status"], "interrupted")

    def test_changed_invocation_does_not_reuse_old_results(self):
        with patch.object(coordinator, "initialize", return_value=self.resources), \
                patch.object(coordinator.measurement, "run", side_effect=self.measure):
            coordinator.run(results_directory=self.results)

        with self.assertRaisesRegex(ValueError, "different invocation"):
            coordinator.run(results_directory=self.results, patient_ids=["different"])


if __name__ == "__main__":
    unittest.main()
