"""
Unit: exomiser.dataset_normalization.test_relational
Layer: Tests
Purpose: Verify relational conversion cleans its own SQL and H2 temporary files.
Contract: Call upgrade directly without a coordinator. Substitute H2 processes,
          use real files and publication, and check cleanup before test teardown.
"""

import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from common import files
from . import relational


class RelationalCleanupTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.source = self.root / "source.h2.db"
        self.source.write_bytes(b"original database")
        self.workspace = {"work": self.root}
        self.artifact = {"id": "relational-test", "role": "relational", "component": "phenotype", "release": "2309",
                         "files": [{"path": str(self.source), "name": self.source.name}]}
        self.dump = self.root / "relational-test.sql"
        self.target = self.root / "native/2309_phenotype/source.mv.db"
        self.target.parent.mkdir(parents=True)
        self.base = self.target.parent / "source.tmp"
        self.h2_files = [Path(str(self.base) + suffix) for suffix in
                         (".mv.db", ".trace.db", ".lock.db", ".temp.db", ".mv.db.tempFile", ".mv.db.newFile")]
        self.unrelated = self.target.parent / "source.tmp.keep"
        self.unrelated.write_text("unrelated data")
        schema_worker = patch.object(relational.schema, "complete_missing_schema", return_value=[])
        self.schema_worker = schema_worker.start()
        self.addCleanup(schema_worker.stop)

    def worker(self, engine, reader, tool, arguments, workspace, label):
        if tool == "Script":
            Path(arguments[arguments.index("-script") + 1]).write_text("SQL export")
            return

        for path in self.h2_files:
            path.write_bytes(b"import data")

    def assert_temporaries_removed(self):
        for path in [self.dump, *self.h2_files]:
            self.assertFalse(path.exists(), str(path))

        self.assertEqual(self.source.read_bytes(), b"original database")
        self.assertEqual(self.unrelated.read_text(), "unrelated data")

    def test_success_keeps_published_database_and_cleans_temporaries(self):
        with patch.object(relational, "_h2", side_effect=self.worker):
            result = relational.upgrade(self.artifact, {}, self.workspace)

        self.assert_temporaries_removed()
        self.assertEqual(self.target.read_bytes(), b"import data")
        self.assertEqual(result[0]["files"][0]["path"], str(self.target))

    def test_failure_before_file_creation_preserves_original_error(self):
        error = ValueError("cannot start H2")

        with patch.object(relational, "_h2", side_effect=error):
            with self.assertRaises(ValueError) as caught:
                relational.upgrade(self.artifact, {}, self.workspace)

        self.assertIs(caught.exception, error)
        self.assert_temporaries_removed()

    def test_partial_writes_are_cleaned_on_failure_and_interruption(self):
        for stage in ("Script", "RunScript"):
            for error_type in (ValueError, KeyboardInterrupt):
                with self.subTest(stage=stage, error_type=error_type):
                    error = error_type("H2 failed")

                    def fail_after_write(*arguments):
                        self.worker(*arguments)

                        if arguments[2] == stage:
                            raise error

                    with patch.object(relational, "_h2", side_effect=fail_after_write):
                        with self.assertRaises(error_type) as caught:
                            relational.upgrade(self.artifact, {}, self.workspace)

                    self.assertIs(caught.exception, error)
                    self.assert_temporaries_removed()
                    self.assertFalse(self.target.exists())

    def test_publication_failure_cleans_dump_database_and_sidecars(self):
        error = OSError("cannot publish")

        with (patch.object(relational, "_h2", side_effect=self.worker),
              patch.object(relational.staging, "publish", side_effect=error)):
            with self.assertRaises(OSError) as caught:
                relational.upgrade(self.artifact, {}, self.workspace)

        self.assertIs(caught.exception, error)
        self.assert_temporaries_removed()

    def test_schema_failure_cleans_the_unpublished_database(self):
        self.schema_worker.side_effect = ValueError("unsupported schema")
        with patch.object(relational, "_h2", side_effect=self.worker):
            with self.assertRaisesRegex(ValueError, "unsupported schema"):
                relational.upgrade(self.artifact, {}, self.workspace)
        self.assert_temporaries_removed()
        self.assertFalse(self.target.exists())

    def test_cleanup_failure_preserves_import_error_and_attempts_other_files(self):
        error = ValueError("import failed")
        delete = files.delete_file

        def fail_import(*arguments):
            self.worker(*arguments)

            if arguments[2] == "RunScript":
                raise error

        def fail_dump_delete(path, **options):
            if path == self.dump:
                raise PermissionError("dump locked")

            delete(path, **options)

        with (patch.object(relational, "_h2", side_effect=fail_import),
              patch.object(files, "delete_file", side_effect=fail_dump_delete)):
            with self.assertRaises(ValueError) as caught:
                relational.upgrade(self.artifact, {}, self.workspace)

        self.assertIs(caught.exception, error)
        self.assertIn("dump locked", error.__notes__[0])
        self.assertTrue(self.dump.exists())
        self.assertFalse(any(path.exists() for path in self.h2_files))
