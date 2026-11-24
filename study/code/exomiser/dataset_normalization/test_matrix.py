"""
Unit: exomiser.dataset_normalization.test_matrix
Layer: Tests
Purpose: Verify matrix conversion releases its own temporary files on every exit.
Contract: Call upgrade directly without the processing coordinator. Use real
          temporary files and publication; substitute Java execution and inject
          failures. Check cleanup before the test fixture removes its directory.
"""

import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from common import files
from . import matrix


class MatrixCleanupTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.source = self.root / "original.mv"
        self.source.write_bytes(b"original matrix")
        self.workspace = {"work": self.root}
        self.artifact = {"id": "matrix-test", "role": "network", "component": "phenotype", "release": "2309",
                         "files": [{"path": str(self.source), "name": "rw_string_10.mv"}]}
        self.intermediate = self.root / "matrix-test.bin"
        self.target = self.root / "native/2309_phenotype/rw_string_10.mv"
        self.partial = self.target.with_name(self.target.name + ".tmp")
        self.unrelated = self.root / "keep.bin"
        self.unrelated.write_bytes(b"unrelated file")

    def worker(self, engine, reader, name, arguments, workspace, label):
        Path(arguments[1]).write_bytes(b"intermediate" if name == "MvExport" else b"converted matrix")

    def assert_temporaries_removed(self):
        self.assertFalse(self.intermediate.exists())
        self.assertFalse(self.partial.exists())
        self.assertEqual(self.source.read_bytes(), b"original matrix")
        self.assertEqual(self.unrelated.read_bytes(), b"unrelated file")

    def test_success_keeps_output_and_removes_intermediate(self):
        with patch.object(matrix.java, "run", side_effect=self.worker):
            result = matrix.upgrade(self.artifact, {}, self.workspace)

        self.assert_temporaries_removed()
        self.assertEqual(self.target.read_bytes(), b"converted matrix")
        self.assertEqual(result[0]["files"][0]["path"], str(self.target))

    def test_export_failure_before_file_creation_preserves_original_error(self):
        error = ValueError("cannot start exporter")

        with patch.object(matrix.java, "run", side_effect=error):
            with self.assertRaises(ValueError) as caught:
                matrix.upgrade(self.artifact, {}, self.workspace)

        self.assertIs(caught.exception, error)
        self.assert_temporaries_removed()

    def test_partial_writes_are_removed_on_failure_and_interruption(self):
        for stage in ("MvExport", "MvImport"):
            for error_type in (ValueError, KeyboardInterrupt):
                with self.subTest(stage=stage, error_type=error_type):
                    error = error_type("conversion interrupted")

                    def fail_after_write(*arguments):
                        self.worker(*arguments)

                        if arguments[2] == stage:
                            raise error

                    with patch.object(matrix.java, "run", side_effect=fail_after_write):
                        with self.assertRaises(error_type) as caught:
                            matrix.upgrade(self.artifact, {}, self.workspace)

                    self.assertIs(caught.exception, error)
                    self.assert_temporaries_removed()
                    self.assertFalse(self.target.exists())

    def test_publication_failure_removes_both_temporary_files(self):
        error = OSError("rename failed")

        with (patch.object(matrix.java, "run", side_effect=self.worker),
              patch.object(matrix.staging, "publish", side_effect=error)):
            with self.assertRaises(OSError) as caught:
                matrix.upgrade(self.artifact, {}, self.workspace)

        self.assertIs(caught.exception, error)
        self.assert_temporaries_removed()

    def test_cleanup_failure_preserves_conversion_error_and_attempts_other_file(self):
        conversion_error = ValueError("import failed")
        delete_file = files.delete_file

        def fail_import(*arguments):
            self.worker(*arguments)

            if arguments[2] == "MvImport":
                raise conversion_error

        def fail_intermediate_delete(path, **options):
            if path == self.intermediate:
                raise PermissionError("intermediate is locked")

            delete_file(path, **options)

        with (patch.object(matrix.java, "run", side_effect=fail_import),
              patch.object(files, "delete_file", side_effect=fail_intermediate_delete)):
            with self.assertRaises(ValueError) as caught:
                matrix.upgrade(self.artifact, {}, self.workspace)

        self.assertIs(caught.exception, conversion_error)
        self.assertIn("intermediate is locked", conversion_error.__notes__[0])
        self.assertFalse(self.partial.exists())

    def test_cleanup_failure_after_success_is_reported(self):
        error = PermissionError("delete failed")

        with (patch.object(matrix.java, "run", side_effect=self.worker),
              patch.object(files, "delete_file", side_effect=error) as delete):
            with self.assertRaises(PermissionError) as caught:
                matrix.upgrade(self.artifact, {}, self.workspace)

        self.assertIs(caught.exception, error)
        self.assertEqual(delete.call_count, 2)
