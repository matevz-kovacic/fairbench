"""Phen2Disease passes every integrity constraint to the publishing owner."""

import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from phen2disease import acquisition


class AcquisitionTest(unittest.TestCase):
    def test_all_constraints_reach_the_shared_downloader(self):
        resource = {"url": "https://example.org/archive.bin", "sha256": "a" * 64, "md5": "b" * 32, "bytes": 123}

        with tempfile.TemporaryDirectory() as temporary, patch.object(acquisition.http, "download_file") as download:
            acquisition.obtain(resource, temporary)

        self.assertEqual(download.call_args.kwargs, {"expected_sha256": "a" * 64, "expected_md5": "b" * 32, "expected_bytes": 123})

    def test_invalid_names_are_rejected_before_downloading(self):
        with tempfile.TemporaryDirectory() as temporary, patch.object(acquisition.http, "download_file") as download:
            for name in ("", ".", "..", "../file", "a\\file", "C:file", None):
                with self.subTest(name=name), self.assertRaises(ValueError):
                    acquisition.obtain({"url": "https://example.org/archive", "name": name}, Path(temporary))

        download.assert_not_called()
