"""A clean preparation must not depend on mutable upstream evidence bytes."""

import gzip
import hashlib
import tempfile
import unittest
from datetime import date
from pathlib import Path
from unittest.mock import Mock

from common import files
from . import evidence


class PreservedEvidenceTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        raw = b"gene\tdisease\nA\tB\n"
        self.archive = self.root / "gencc.tsv.gz"
        self.archive.write_bytes(gzip.compress(raw, mtime=0))
        self.settings = {"gencc": {"url": "https://example.org/mutable", "available_at": "2020-01-01",
                                   "sha256": hashlib.sha256(raw).hexdigest(), "archive": files.identity(self.archive)}}

    def test_clean_and_repeated_acquisition_needs_no_network(self):
        download = Mock(side_effect=AssertionError("No mutable download"))
        options = {"study_date": date(2020, 2, 1), "download": download}
        first = evidence.acquire(self.settings, self.root / "inputs", **options)
        second = evidence.acquire(self.settings, self.root / "inputs", **options)
        self.assertEqual(first, second)
        self.assertEqual(first["gencc"]["sha256"], self.settings["gencc"]["sha256"])
        download.assert_not_called()

    def test_invalid_payload_never_publishes_or_leaves_a_temporary(self):
        self.settings["gencc"]["sha256"] = "0" * 64

        with self.assertRaisesRegex(ValueError, "Uncompressed"):
            evidence.acquire(self.settings, self.root / "inputs", study_date=date(2020, 2, 1))

        self.assertFalse(list((self.root / "inputs").rglob("*.tsv*")))

    def test_changed_archive_is_refused(self):
        self.archive.write_bytes(b"changed")

        with self.assertRaisesRegex(ValueError, "Bundled"):
            evidence.acquire(self.settings, self.root / "inputs", study_date=date(2020, 2, 1))

    def test_equivalent_path_representation_does_not_change_archive_identity(self):
        self.settings["gencc"]["archive"]["path"] = self.archive
        result = evidence.acquire(self.settings, self.root / "inputs", study_date=date(2020, 2, 1))
        self.assertEqual(result["gencc"]["sha256"], self.settings["gencc"]["sha256"])
