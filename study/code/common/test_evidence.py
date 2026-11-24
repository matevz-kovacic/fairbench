"""Preserve original dating metadata without copying acquired study databases."""

import tempfile
import unittest
from pathlib import Path
from zipfile import ZipFile

from . import evidence, files


class EvidenceTests(unittest.TestCase):
    def test_dating_documents_survive_without_archiving_work_or_downloads(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary) / "inputs"
            manifest = root / "manifest.json"
            files.write_json(manifest, {"study": "fixture"})

            for name in ("evidence/source.snapshot", "evidence/source.snapshot.download.json",
                         "downloads/large.zip", "work/temporary.db"):
                path = root / name
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(name.encode())

            result = evidence.preserve(manifest, Path(temporary) / "results/evidence.zip")

            with ZipFile(result["path"]) as archive:
                self.assertEqual(set(archive.namelist()), {"manifest.json", "evidence/source.snapshot",
                                                          "evidence/source.snapshot.download.json"})
                self.assertEqual(archive.read("evidence/source.snapshot"), b"evidence/source.snapshot")
