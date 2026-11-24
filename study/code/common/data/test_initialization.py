"""Independent common initialization passes explicit handles and owns its policy."""

import subprocess
import sys
import tempfile
import unittest
from datetime import date
from pathlib import Path
from unittest.mock import patch

from . import initialize, catalogue, references, sources, batch, storage


class CommonInitializationTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.directory = Path(temporary.name)

    def test_common_initialization_imports_no_measured_system(self):
        result = subprocess.run([sys.executable, "-B", "-c",
                                 "import common.data, sys; assert not any(n == 'exomiser' or n.startswith('exomiser.') for n in sys.modules)"],
                                capture_output=True, text=True, check=False)
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_explicit_handles_flow_through_shared_initialization(self):
        source, reference, prepared = object(), object(), object()
        settings = {"patient_sources": [], "patient_preparation": {}, "novelty": {}}

        with (patch.object(sources, "initialize", return_value=source),
              patch.object(references, "initialize", return_value=reference) as acquire,
              patch.object(catalogue, "prepare", return_value=prepared) as prepare,
              patch.object(batch, "prepare", return_value=object()) as inputs,
              patch.object(storage, "publish", side_effect=lambda handle, expected: handle)):
            handle = initialize(date(2026, 10, 23), self.directory, settings)

        self.assertIs(acquire.call_args.args[2], source)
        self.assertEqual(prepare.call_args.args[:2], (source, reference))
        self.assertIs(handle.patients, prepared)
        inputs.assert_called_once_with(prepared, None)

    def test_reference_failure_prevents_catalogue_publication(self):
        with (patch.object(sources, "initialize"),
              patch.object(references, "initialize", side_effect=ValueError("checksum")),
              patch.object(catalogue, "prepare") as prepare):
            with self.assertRaisesRegex(ValueError, "checksum"):
                initialize(date(2026, 10, 23), self.directory, {"patient_sources": [], "patient_preparation": {}})

        prepare.assert_not_called()
