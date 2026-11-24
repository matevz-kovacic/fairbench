"""
Unit: exomiser.adapters.test_files
Layer: Tests
Purpose: Verify explicit file cleanup and preservation of primary failures.
Contract: Real temporary files; no recursive deletion or coordinator cleanup.
"""

import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from common import files
from . import staging


class AtomicPublicationTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.destination = self.root / "result"
        self.destination.write_bytes(b"previous result")
        self.temporary = self.root / "result.tmp"

    def test_success_publishes_complete_file_and_removes_temporary(self):
        with files.atomic_file(self.destination) as temporary:
            temporary.write_bytes(b"new result")
            self.assertEqual(self.destination.read_bytes(), b"previous result")
        self.assertEqual(self.destination.read_bytes(), b"new result")
        self.assertFalse(self.temporary.exists())

    def test_copy_with_wrong_checksum_never_replaces_the_previous_file(self):
        source = self.root / "source"
        source.write_bytes(b"changed after verification")

        with self.assertRaisesRegex(ValueError, "expected SHA-256"):
            files.copy_atomic(source, self.destination, expected_sha256="0" * 64)

        self.assertEqual(self.destination.read_bytes(), b"previous result")
        self.assertFalse(self.temporary.exists())

    def test_failed_or_interrupted_write_keeps_previous_result(self):
        for error in (OSError("disk full"), KeyboardInterrupt()):
            with self.subTest(error=type(error).__name__):
                with self.assertRaises(type(error)) as caught:
                    with files.atomic_file(self.destination) as temporary:
                        temporary.write_bytes(b"partial result")
                        raise error
                self.assertIs(caught.exception, error)
                self.assertFalse(self.temporary.exists())
                self.assertEqual(self.destination.read_bytes(), b"previous result")

    def test_failed_publication_cleans_completed_temporary(self):
        with patch.object(Path, "replace", side_effect=PermissionError("destination locked")):
            with self.assertRaises(PermissionError):
                files.write_json(self.destination, {"ready": True})
        self.assertFalse(self.temporary.exists())
        self.assertEqual(self.destination.read_bytes(), b"previous result")

    def test_staging_cleans_a_failed_copy_without_coordinator_cleanup(self):
        source = self.root / "source"
        source.write_bytes(b"source data")
        artifact = {"id": "source", "role": "support", "component": "phenotype", "release": "test",
                    "files": [{"path": str(source), "name": source.name}]}
        target = self.root / "native/test_phenotype/source"

        def failed_copy(source, destination):
            Path(destination).write_bytes(b"partial")
            raise OSError("copy failed")

        with (patch.object(staging.os, "link", side_effect=OSError("different volumes")),
              patch.object(staging.shutil, "copyfile", side_effect=failed_copy)):
            with self.assertRaisesRegex(OSError, "copy failed"):
                staging.preserve(artifact, {"work": self.root})
        self.assertFalse(target.exists())
        self.assertFalse(target.with_name("source.tmp").exists())
        self.assertEqual(source.read_bytes(), b"source data")


class FileCleanupTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.paths = [self.root / name for name in ("first", "second", "third")]

        for path in self.paths:
            path.write_text("temporary data")

    def test_only_listed_files_are_deleted_and_absent_files_are_ignored(self):
        files.delete_files([self.paths[0], self.root / "absent"])
        self.assertFalse(self.paths[0].exists())
        self.assertTrue(self.paths[1].exists())

    def test_all_paths_are_attempted_and_cleanup_failures_are_reported(self):
        errors = [PermissionError("first locked"), PermissionError("second locked")]
        delete = files.delete_file

        def fail_two_paths(path, **options):
            if path in self.paths[:2]:
                raise errors[self.paths.index(path)]

            delete(path, **options)

        with patch.object(files, "delete_file", side_effect=fail_two_paths):
            with self.assertRaises(PermissionError) as caught:
                files.delete_files(self.paths)

        self.assertIs(caught.exception, errors[0])
        self.assertIn(str(self.paths[1]), errors[0].__notes__[0])
        self.assertFalse(self.paths[2].exists())

    def test_existing_failure_receives_cleanup_errors_without_replacement(self):
        failure = KeyboardInterrupt("original interruption")

        with patch.object(files, "delete_file", side_effect=PermissionError("locked")) as delete:
            files.delete_files(self.paths, failure=failure)

        self.assertEqual(delete.call_count, 3)
        self.assertEqual(len(failure.__notes__), 3)

    def test_directories_are_not_deleted_recursively(self):
        directory = self.root / "keep-directory"
        directory.mkdir()
        child = directory / "keep-file"
        child.write_text("keep")

        with self.assertRaises(OSError):
            files.delete_files([directory, self.paths[0]])

        self.assertEqual(child.read_text(), "keep")
        self.assertFalse(self.paths[0].exists())
