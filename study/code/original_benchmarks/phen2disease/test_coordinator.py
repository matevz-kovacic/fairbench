"""Verify orchestration and failure boundaries without acquiring or scoring data."""

import tempfile
import unittest
from contextlib import contextmanager
from pathlib import Path
from types import ModuleType, SimpleNamespace
from unittest.mock import Mock, patch

from original_benchmarks.phen2disease import Subsystems, coordinator
from original_benchmarks.phen2disease.configuration import read_settings
from original_benchmarks.phen2disease.models import Resource


class CoordinatorTest(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()
        self.events = []
        self.study = SimpleNamespace(directory=self.root / "results", reporter=object())
        self.results = Resource(self.study.directory, self.study.directory / "manifest.json")
        self.handles = {}
        owners = {}

        for name in ("patients", "engine", "reference", "dataset_intervals", "planning"):
            directory = self.root / "data" / name
            self.handles[name] = Resource(directory, directory / "manifest.json")
            owner = ModuleType(name)
            owner.initialize = Mock(side_effect=self.initializer(name))
            owners[name] = owner

        execution = ModuleType("execution")
        execution.open = Mock(side_effect=self.open_study)
        execution.complete = Mock(side_effect=lambda *arguments: self.events.append("complete"))
        measurement = ModuleType("measurement")
        measurement.run = Mock(side_effect=self.measure)
        reporting = ModuleType("reporting")
        reporting.run = Mock(side_effect=lambda *arguments: self.events.append("report"))
        finalization = ModuleType("finalization")
        finalization.run = Mock(side_effect=lambda *arguments: self.events.append("finalize"))
        self.subsystems = Subsystems(execution=execution, measurement=measurement, reporting=reporting, finalization=finalization, **owners)

    def initializer(self, name):
        def initialize(*arguments):
            self.events.append(name)

            return self.handles[name]

        return initialize

    @contextmanager
    def open_study(self, settings):
        self.events.append("open")

        try:
            yield self.study

        except BaseException:
            self.events.append("failed")
            raise

        finally:
            self.events.append("close")

    def measure(self, resources, settings, study, *, baseline=None):
        self.events.append("measure")

        return self.results

    def run_study(self, **options):
        return coordinator.run(self.subsystems, data_root=self.root / "data",
                               results_directory=self.root / "results", **options)

    def test_historical_mode_restores_inputs_and_plan_without_reacquiring_reference(self):
        baseline = {"verified": True}
        names = {"patients": "patients", "reference": "reference", "datasets": "dataset_intervals", "plan": "planning"}

        def restore(document, name, settings, study, resource_type):
            self.assertIs(document, baseline)

            return self.handles[names[name]]

        with patch.object(coordinator.checkpoints, "read", return_value=baseline), \
                patch.object(coordinator.checkpoints, "restore", side_effect=restore), \
                patch.object(coordinator.checkpoints, "verify_engine") as verify:
            self.run_study(fairbench_only=True)

        for name in ("patients", "reference", "dataset_intervals", "planning"):
            getattr(self.subsystems, name).initialize.assert_not_called()

        self.subsystems.engine.initialize.assert_called_once()
        verify.assert_called_once_with(baseline, self.handles["engine"])
        self.assertIs(self.subsystems.measurement.run.call_args.kwargs["baseline"], baseline)
        self.assertEqual(self.subsystems.measurement.run.call_args.args[1].mode, "historical")

    def test_passes_explicit_resources_in_lifecycle_order(self):
        result = self.run_study(patient_ids=["TAF1/case2", "TAF1/case1"])
        resources, settings, study = self.subsystems.measurement.run.call_args.args
        self.assertIs(result["results"], self.results)
        self.assertIs(study, self.study)
        self.assertIs(resources.patients, self.handles["patients"])
        self.assertIs(resources.engine, self.handles["engine"])
        self.assertIs(resources.reference, self.handles["reference"])
        self.assertIs(resources.datasets, self.handles["dataset_intervals"])
        self.assertIs(resources.plan, self.handles["planning"])
        self.assertEqual(settings.patient_ids, ("TAF1/case1", "TAF1/case2"))
        self.subsystems.planning.initialize.assert_called_once_with(
            settings, resources.patients, resources.engine, resources.reference, resources.datasets, study)
        self.subsystems.finalization.run.assert_called_once_with(resources, self.results, settings, study)
        self.subsystems.reporting.run.assert_called_once_with(resources, self.results, settings, study)
        self.subsystems.execution.complete.assert_called_once_with(study, self.results)
        self.assertEqual(self.events, ["open", "patients", "engine", "reference", "dataset_intervals",
                                       "planning", "measure", "report", "finalize", "complete", "close"])

    def test_initialization_failure_exits_without_starting_measurements(self):
        self.subsystems.engine.initialize.side_effect = OSError("engine acquisition failed")

        with self.assertRaisesRegex(OSError, "engine acquisition failed"):
            self.run_study()

        self.subsystems.reference.initialize.assert_not_called()
        self.subsystems.measurement.run.assert_not_called()
        self.subsystems.finalization.run.assert_not_called()
        self.subsystems.execution.complete.assert_not_called()
        self.assertEqual(self.events[-2:], ["failed", "close"])

    def test_measurement_failure_does_not_finalize_incomplete_results(self):
        self.subsystems.measurement.run.side_effect = ValueError("scorer failed")

        with self.assertRaisesRegex(ValueError, "scorer failed"):
            self.run_study()

        self.subsystems.finalization.run.assert_not_called()
        self.subsystems.execution.complete.assert_not_called()
        self.assertEqual(self.events[-2:], ["failed", "close"])

    def test_interruption_reaches_execution_owner(self):
        self.subsystems.measurement.run.side_effect = KeyboardInterrupt()

        with self.assertRaises(KeyboardInterrupt):
            self.run_study()

        self.subsystems.finalization.run.assert_not_called()
        self.subsystems.execution.complete.assert_not_called()
        self.assertEqual(self.events[-2:], ["failed", "close"])

    def test_failed_finalization_cannot_mark_run_complete(self):
        self.subsystems.finalization.run.side_effect = OSError("owner cleanup failed")

        with self.assertRaisesRegex(OSError, "owner cleanup failed"):
            self.run_study()

        self.subsystems.execution.complete.assert_not_called()
        self.assertEqual(self.events[-2:], ["failed", "close"])

    def test_report_failure_keeps_inputs_and_cannot_mark_run_complete(self):
        self.subsystems.reporting.run.side_effect = OSError("report write failed")

        with self.assertRaisesRegex(OSError, "report write failed"):
            self.run_study()

        self.subsystems.finalization.run.assert_not_called()
        self.subsystems.execution.complete.assert_not_called()
        self.assertEqual(self.events[-2:], ["failed", "close"])

    def test_deep_inspection_is_only_enabled_explicitly(self):
        self.run_study()
        self.assertFalse(self.subsystems.measurement.run.call_args.args[1].deep_inspection)
        self.run_study(deep_inspection=True)
        self.assertTrue(self.subsystems.measurement.run.call_args.args[1].deep_inspection)


class ConfigurationTest(unittest.TestCase):
    def test_original_cohort_is_owned_by_its_separate_benchmark(self):
        settings = read_settings()
        root = Path(__file__).resolve().parents[2]
        self.assertEqual(settings.directories.data, root / "data/original_benchmarks")
        self.assertEqual(settings.directories.patients, settings.directories.system / "patients")
        self.assertEqual(settings.directories.system, root / "data/original_benchmarks/phen2disease" / settings.study_id)
        self.assertEqual(settings.directories.results, root / "results/original_benchmarks/phen2disease" / settings.study_id)
        self.assertTrue(settings.catalogue.is_file())

    def test_data_root_overrides_do_not_move_results_into_cleanup_scope(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary).resolve()

            with self.assertRaisesRegex(ValueError, "phen2disease_results_path"):
                read_settings(data_root=root / "data", results_directory=root / "data/results")

            with self.assertRaisesRegex(ValueError, "phen2disease_results_path"):
                read_settings(data_root=root / "results/data", results_directory=root / "results")

    def test_configuration_does_not_create_directories(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary).resolve()
            read_settings(data_root=root / "data", results_directory=root / "results")
            self.assertEqual(list(root.iterdir()), [])


if __name__ == "__main__":
    unittest.main()
