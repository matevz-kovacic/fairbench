"""Release consumed archives on every exit while preserving their identities."""

import shutil
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

from common import files
from . import acquisition, reference
from .dataset_normalization import _database
from .models import Resource


class StorageTests(unittest.TestCase):
    def test_released_reference_is_closed_and_removed_on_success_and_interruption(self):
        for interrupted in (False, True):
            with self.subTest(interrupted=interrupted), tempfile.TemporaryDirectory() as temporary:
                root = Path(temporary).resolve()
                specification = {}

                for name in ("knowledge", "outputs"):
                    path = root / (name + ".zip")

                    with zipfile.ZipFile(path, "w") as archive:
                        archive.writestr("payload", name)

                    specification[name] = {"path": str(path)}
                    path.with_suffix(".zip.download.json").write_text("receipt")

                manifest = root / "manifest.json"
                files.write_json(manifest, specification)

                try:
                    with reference.opened(Resource(root, manifest)) as archives:
                        self.assertEqual([archive.read("payload") for archive in archives], [b"knowledge", b"outputs"])

                        if interrupted:
                            raise KeyboardInterrupt()

                except KeyboardInterrupt:
                    self.assertTrue(interrupted)

                self.assertEqual(list(root.glob("*.zip")), [])
                self.assertEqual(len(list(root.glob("*.download.json"))), 2)
                self.assertTrue(manifest.exists())
                self.assertTrue(all(archive.fp is None for archive in archives))

    def test_consumed_state_copy_is_removed_after_reader_failure(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            borrowed = root / "borrowed"
            borrowed.write_bytes(b"unchanged input")
            destination = root / "state"

            def obtain(specification, path):
                shutil.copyfile(borrowed, path)

                return path

            with patch.object(acquisition, "obtain", side_effect=obtain):
                with self.assertRaisesRegex(RuntimeError, "reader failed"):
                    with acquisition.consumed({}, destination) as path:
                        self.assertEqual(path.read_bytes(), borrowed.read_bytes())
                        raise RuntimeError("reader failed")

            self.assertFalse(destination.exists())
            self.assertEqual(borrowed.read_bytes(), b"unchanged input")

    def test_only_the_replaced_hpo_projection_is_skipped_during_extraction(self):
        prefix = "author/lib/compiled_database/"
        self.assertEqual(_database(prefix + "DB_COMPILED_HPO_PHENOTYPE_GENE"), "DB_COMPILED_HPO_PHENOTYPE_GENE")
        self.assertIsNone(_database(prefix + "DB_COMPILED_HPO_PHENOTYPE_GENE", replace_profiles=True))
        self.assertEqual(_database(prefix + "hpo.obo", replace_profiles=True), "hpo.obo")
        self.assertEqual(_database(prefix + "DB_OTHER", replace_profiles=True), "DB_OTHER")


if __name__ == "__main__":
    unittest.main()
