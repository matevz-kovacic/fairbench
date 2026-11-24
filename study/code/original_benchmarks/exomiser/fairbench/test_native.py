"""Reuse the main conversion fixtures against the original 14.0.2 libraries."""

import os
from pathlib import Path
import tempfile
import unittest

from common import files
from exomiser.test_native_workers import NativeWorkerTests

from ..configuration import read_settings
from . import snapshots


@unittest.skipUnless(os.environ.get("EXOMISER_REASSESSMENT_NATIVE_TESTS") == "1",
                     "Opt in to real Java normalization fixtures for the original runtime")
class OriginalRuntimeTests(NativeWorkerTests):
    __unittest_skip__ = False

    @classmethod
    def setUpClass(cls):
        settings = read_settings()
        cls.engine = snapshots.initialize(settings, files.read_json(settings.catalogue))
        cls.temporary = tempfile.TemporaryDirectory(prefix="exomiser-original-converters-")
        cls.directory = Path(cls.temporary.name).resolve()
        cls.addClassCleanup(cls.temporary.cleanup)

    def assert_vendor_differences(self, report):
        # The raw properties remain intact, but 14.0.2 does not expose these legacy
        # fields in its native model. Unlike version 15, it adds no value translation.
        observed = {(row["kind"], row["field"], row["source"]): row["records"] for row in report["declared_differences"]}
        self.assertEqual(observed, {
            ("declared_absent_by_format", "frequency", "EXAC_AFRICAN_INC_AFRICAN_AMERICAN"): 1,
            ("declared_absent_by_format", "pathogenicity", "M_CAP"): 1,
        })

if __name__ == "__main__":
    unittest.main()
