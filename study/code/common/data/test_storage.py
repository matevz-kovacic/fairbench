"""Readiness publication is the boundary between one writer and independent readers."""

import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from datetime import date
from pathlib import Path
from threading import Event
from unittest.mock import patch

from common import files
from patients.models import PatientCatalogue, PreparedInputs
from patients.references.models import PatientReferences
from patients.sources.models import PatientSources
from . import initialize, load, batch, catalogue, references, sources, storage, locking


class ReadinessTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.date = date(2026, 10, 23)
        self.settings = {"patient_sources": [], "patient_preparation": {}, "novelty": {}}
        directory = self.root / "patients" / "fixture"
        source = directory / "sources.json"
        files.write_json(source, {"releases": []})
        reference = directory / "references.json"
        files.write_json(reference, {})
        manifest = directory / "manifest.json"
        files.write_json(manifest, {})
        inputs = directory / "inputs.json"
        files.write_json(inputs, {"schema": 1, "entries": {}})
        self.sources = PatientSources(directory, source, self.date, ())
        self.references = PatientReferences(directory, reference, directory / "publications.json",
                                            directory / "genes.tsv", directory / "reference.fa", ("bcftools",))
        self.patients = PatientCatalogue(directory, manifest, directory / "patients.jsonl", directory / "repository.tar.gz",
                                         directory / "vcfs.tar", self.references.reference, ("bcftools",))
        self.inputs = PreparedInputs(directory, inputs, {})

        for adapter, name, value in ((sources, "initialize", self.sources), (references, "initialize", self.references),
                                     (catalogue, "prepare", self.patients), (batch, "prepare", self.inputs)):
            context = patch.object(adapter, name, return_value=value)
            context.start()
            self.addCleanup(context.stop)

    def test_completed_preparation_is_loaded_without_writes_acquisition_or_locking(self):
        first = initialize(self.date, self.root, self.settings)
        before = {path: (path.stat().st_mtime_ns, files.digest(path)) for path in self.root.rglob("*") if path.is_file()}

        with (patch.object(sources, "initialize", side_effect=AssertionError("no acquisition")),
              patch.object(batch, "prepare", side_effect=AssertionError("no construction")),
              patch.object(locking, "exclusive", side_effect=AssertionError("no writable lock")),
              patch.object(Path, "mkdir", side_effect=AssertionError("no writes"))):
            self.assertEqual(load(self.date, self.root, self.settings), first)
            self.assertEqual(initialize(self.date, self.root, self.settings), first)

        self.assertEqual(before, {path: (path.stat().st_mtime_ns, files.digest(path))
                                  for path in self.root.rglob("*") if path.is_file()})

    def test_failed_or_interrupted_input_preparation_never_publishes_readiness(self):
        for error in (ValueError("normalizer failed"), KeyboardInterrupt()):
            with self.subTest(error=type(error).__name__), patch.object(batch, "prepare", side_effect=error):
                with self.assertRaises(type(error)):
                    initialize(self.date, self.root, self.settings)

            with self.assertRaisesRegex(ValueError, "not prepared"):
                load(self.date, self.root, self.settings)

        self.assertFalse(list(self.root.rglob("ready.json")))

    def test_concurrent_preparers_build_one_generation_once(self):
        acquired, release = Event(), Event()

        def prepare(*arguments):
            acquired.set()

            if not release.wait(5):
                raise TimeoutError("Test preparer was not released")

            return self.inputs

        with patch.object(batch, "prepare", side_effect=prepare) as build, ThreadPoolExecutor(max_workers=2) as pool:
            first = pool.submit(initialize, self.date, self.root, self.settings)

            try:
                self.assertTrue(acquired.wait(3))
                second = pool.submit(initialize, self.date, self.root, self.settings)

            finally:
                release.set()

            self.assertEqual(first.result(timeout=5), second.result(timeout=5))

        self.assertEqual(build.call_count, 1)

    def test_readers_refuse_changed_preparation_metadata(self):
        initialize(self.date, self.root, self.settings)
        files.write_json(self.inputs.manifest, {"schema": 1, "entries": {}, "changed": True})

        with self.assertRaisesRegex(ValueError, "metadata changed"):
            load(self.date, self.root, self.settings)

    def test_evidence_location_does_not_depend_on_the_frozen_source_directory(self):
        first = {"novelty": {"audit": {"path": "/app/common/data/audit.tsv", "sha256": "a" * 64, "bytes": 10}}}
        second = {"novelty": {"audit": {"path": "/app/results/implementation/common/data/audit.tsv", "sha256": "a" * 64, "bytes": 10}}}
        self.assertEqual(storage.request(self.date, first), storage.request(self.date, second))

    def test_policy_change_requires_a_separate_completed_generation(self):
        initialize(self.date, self.root, self.settings)

        with self.assertRaisesRegex(ValueError, "not prepared"):
            load(self.date, self.root, {**self.settings, "new_policy": True})
