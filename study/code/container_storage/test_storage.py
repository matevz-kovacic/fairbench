"""Storage migration, interrupted publication, reset isolation and Docker ownership."""

import json
import io
import os
import sqlite3
import tempfile
import unittest
from contextlib import closing
from dataclasses import replace
from pathlib import Path
from unittest.mock import ANY, patch

from common import files
from . import cli, coordinator, locking, transfer
from .layout import Layout, ORIGINAL_SYSTEMS, validate_arguments


class StorageTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        root = Path(self.temporary.name).resolve()
        self.layout = Layout(*(root / name for name in ("data", "results", "legacy", "exports", "control")), project=root)
        self.layout.control.mkdir()

    def write(self, path, text="fixture"):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)

    def seed(self, system="exomiser"):
        coordinator._import(system, self.layout)

    def test_import_excludes_only_known_scratch_and_reuses_published_volume(self):
        source = self.layout.legacy / "exomiser"
        self.write(source / "2026/datasets/downloads/archive.zip")
        self.write(source / "2026/datasets/snapshot-abandoned/huge.mv")
        self.write(self.layout.exports / "exomiser/2026/records.csv")
        self.write(self.layout.exports / "exomiser/2026/processing/work/huge.mv")
        self.seed()
        destination = self.layout.data / "exomiser"
        self.assertTrue((destination / "2026/datasets/downloads/archive.zip").exists())
        self.assertFalse((destination / "2026/datasets/snapshot-abandoned").exists())
        self.assertFalse((self.layout.results / "exomiser/2026/processing").exists())

        with patch.object(transfer, "entries", side_effect=AssertionError("Must not rescan host inputs")):
            self.seed()

    def test_interruption_between_file_publication_and_receipt_is_resumable(self):
        self.write(self.layout.legacy / "exomiser/data.txt")
        real_copy = transfer.copy

        def interrupted(*args, **kwargs):
            real_copy(*args, **kwargs)
            raise KeyboardInterrupt()

        with patch.object(transfer, "copy", side_effect=interrupted), self.assertRaises(KeyboardInterrupt):
            self.seed()

        self.assertFalse((self.layout.control / "data-exomiser.json").exists())
        self.seed()
        self.assertEqual((self.layout.data / "exomiser/data.txt").read_text(), "fixture")

    def test_truncated_last_receipt_is_removed_before_retry(self):
        path = self.layout.control / "journal.jsonl"
        path.write_bytes(b'{"file":"a","bytes":1}\n{"file":')
        self.assertEqual(transfer.journal(path), {"a": {"bytes": 1}})
        self.assertEqual(path.read_bytes(), b'{"file":"a","bytes":1}\n')

    def test_mismatched_copy_never_replaces_destination_and_cleans_temporary(self):
        source, destination = self.layout.legacy / "source", self.layout.data / "target"
        self.write(source, "new")
        self.write(destination, "old")

        with patch.object(files, "digest", return_value="bad"), self.assertRaisesRegex(ValueError, "checksum"):
            transfer.copy(source, destination)

        self.assertEqual(destination.read_text(), "old")
        self.assertFalse(destination.with_name("target.tmp").exists())

    def test_unmanaged_existing_destination_is_never_overwritten(self):
        self.write(self.layout.data / "exomiser/file", "existing")
        self.write(self.layout.legacy / "exomiser/file", "legacy")

        with self.assertRaisesRegex(ValueError, "Unmanaged"):
            self.seed()

        self.assertEqual((self.layout.data / "exomiser/file").read_text(), "existing")

    def test_corrupt_imported_database_does_not_publish_readiness(self):
        self.write(self.layout.exports / "exomiser/2026/results.sqlite", "not a database")

        with self.assertRaises(sqlite3.DatabaseError):
            self.seed()

        self.assertFalse((self.layout.control / "results-exomiser.json").exists())

    def test_valid_database_and_frozen_code_survive_import_and_export(self):
        directory = self.layout.exports / "exomiser/2026"
        directory.mkdir(parents=True)

        with closing(sqlite3.connect(directory / "results.sqlite")) as connection, connection:
            connection.execute("CREATE TABLE results (patient TEXT, rank INT)")
            connection.execute("INSERT INTO results VALUES ('patient', 3)")

        code = directory / "implementation/scoring.py"
        self.write(code, "VALUE = 1\n")
        files.write_json(code.parent / "freeze.json", {"files": {"scoring.py": files.digest(code)}})
        self.seed()
        native = self.layout.results / "exomiser/2026/results.sqlite"

        with closing(sqlite3.connect(native)) as connection, connection:
            connection.execute("INSERT INTO results VALUES ('second', 1)")

        coordinator._export("exomiser", self.layout)

        with closing(sqlite3.connect(directory / "results.sqlite")) as connection:
            self.assertEqual(connection.execute("SELECT count(*) FROM results").fetchone()[0], 2)

        self.assertEqual(code.read_text(), "VALUE = 1\n")

    def test_reset_clears_owned_results_and_prevents_legacy_reimport(self):
        self.write(self.layout.legacy / "exomiser/file")
        self.write(self.layout.exports / "exomiser/2026/result.csv")
        self.write(self.layout.data / "patients/shared.txt")
        self.write(self.layout.results / "lirical/2026/result.csv")
        self.seed()
        coordinator._reset("exomiser", self.layout)
        self.seed()
        self.assertEqual(list((self.layout.data / "exomiser").iterdir()), [])
        self.assertEqual(list((self.layout.results / "exomiser").iterdir()), [])
        self.assertEqual(list((self.layout.exports / "exomiser").iterdir()), [])
        self.assertTrue((self.layout.data / "patients/shared.txt").exists())
        self.assertTrue((self.layout.results / "lirical/2026/result.csv").exists())

    def test_export_failure_does_not_publish_a_completion_manifest(self):
        root = self.layout.results / "exomiser/2026"
        self.write(root / "manifest.json", '{"status":"complete"}')
        self.write(root / "records.csv", "result")
        real_copy = transfer.copy

        def fail_records(source, destination, **options):
            if source.name == "records.csv":
                raise PermissionError("locked export")

            return real_copy(source, destination, **options)

        with patch.object(transfer, "copy", side_effect=fail_records), self.assertRaises(PermissionError):
            coordinator._export("exomiser", self.layout)

        self.assertFalse((self.layout.exports / "exomiser/2026/manifest.json").exists())
        self.assertEqual((root / "records.csv").read_text(), "result")

    @unittest.skipUnless(os.name == "posix" and hasattr(os, "geteuid") and os.geteuid() == 0, "Container ownership")
    def test_export_uses_the_linux_project_owner_even_when_not_uid_1000(self):
        project = Path(self.temporary.name) / "project"
        project.mkdir()
        os.chown(project, 12345, 12345)
        self.write(self.layout.results / "exomiser/2026/records.csv", "result")
        transfer.export(self.layout.results / "exomiser", self.layout.exports / "exomiser",
                        self.layout.control, "exomiser", project=project)

        for path in (self.layout.exports / "exomiser", self.layout.exports / "exomiser/2026",
                     self.layout.exports / "exomiser/2026/records.csv"):
            self.assertEqual((path.stat().st_uid, path.stat().st_gid), (12345, 12345))

    def test_interrupted_reset_requires_completion_before_launch(self):
        self.seed()

        with patch.object(transfer, "clear", side_effect=OSError("interrupted")), self.assertRaises(OSError):
            coordinator._reset("exomiser", self.layout)

        with self.assertRaisesRegex(ValueError, "Interrupted reset"):
            self.seed()

        coordinator._reset("exomiser", self.layout)
        self.seed()

    def test_docker_arguments_cannot_redirect_results_outside_owned_volume(self):
        validate_arguments("exomiser", ["--data-root", str(self.layout.data), "--results=" + str(self.layout.results / "exomiser/test")], self.layout)

        for arguments in (["--data-root=/tmp"], ["--results", str(self.layout.results / "lirical")]):
            with self.subTest(arguments=arguments), self.assertRaises(ValueError):
                validate_arguments("exomiser", arguments, self.layout)

    def test_original_scope_has_separate_paths_and_no_main_patient_volume(self):
        with patch.dict(os.environ, {"FAIRBENCH_STORAGE_SCOPE": "original"}):
            layout = Layout.configured()

        self.assertEqual(layout.data, Path("/app/data/original_benchmarks"))
        self.assertEqual(layout.systems, ORIGINAL_SYSTEMS)
        self.assertTrue(layout.original)

        with self.assertRaises(ValueError):
            layout.volumes("patients")

    def test_reset_requires_an_explicit_scope_before_any_mutation(self):
        with patch.object(coordinator, "manage") as manage, patch("sys.stderr", io.StringIO()):
            with self.assertRaises(SystemExit) as error:
                cli.main(["reset"])

        self.assertEqual(error.exception.code, 2)
        manage.assert_not_called()

    @unittest.skipUnless(os.name == "posix", "Linux Docker locking")
    def test_original_run_uses_its_module_without_requiring_main_preparation(self):
        layout = replace(self.layout, original=True, systems=ORIGINAL_SYSTEMS)

        with patch.object(coordinator.process, "execute", return_value=0) as execute:
            self.assertEqual(coordinator.run("phen2gene", ["--dry-run"], layout), 0)

        execute.assert_called_once_with("phen2gene", ["--dry-run"], original=True, check=ANY)
        self.assertFalse((layout.data / "patients").exists())
        self.assertTrue((layout.data / "locks").is_dir())

    @unittest.skipUnless(os.name == "posix", "Linux Docker locking")
    def test_readers_coexist_but_preparation_and_reset_cannot_overlap_readers(self):
        with locking.hold(self.layout.control, ["patients", "exomiser"], readers=["patients"]):
            with locking.hold(self.layout.control, ["patients", "lirical"], readers=["patients"]):
                with self.assertRaisesRegex(RuntimeError, "in use"):
                    coordinator.manage("reset", "all", self.layout)

            with self.assertRaisesRegex(RuntimeError, "in use"):
                locking_context = locking.hold(self.layout.control, ["patients"])
                with locking_context:
                    pass

        self.assertFalse(any(self.layout.control.glob("reset-*.json")))

    @unittest.skipUnless(os.name == "posix", "Linux Docker locking")
    def test_failed_scientific_child_still_exports_results_and_returns_failure(self):
        self.seed("patients")

        def failed(system, arguments, **options):
            self.write(self.layout.results / "exomiser/2026/records.csv", "saved")

            return 42

        with patch.object(coordinator.process, "execute", side_effect=failed):
            self.assertEqual(coordinator.run("exomiser", [], self.layout), 42)

        self.assertEqual((self.layout.exports / "exomiser/2026/records.csv").read_text(), "saved")

    @unittest.skipUnless(os.name == "posix", "Linux Docker symlinks")
    def test_import_rejects_links_without_reading_the_external_target(self):
        root = self.layout.legacy / "exomiser"
        root.mkdir(parents=True)
        (root / "outside").symlink_to("/etc/passwd")

        with self.assertRaisesRegex(ValueError, "link"):
            self.seed()


if __name__ == "__main__":
    unittest.main()
