"""The shared study date and explicitly configured patient providers travel together."""

import tempfile
import unittest
from datetime import date
from pathlib import Path
from unittest.mock import patch

from . import configuration
from common.data import configuration as shared_configuration


class ConfigurationTests(unittest.TestCase):
    def test_normalizer_uses_wsl_on_windows_and_native_bcftools_on_linux(self):
        for system, expected in (("Windows", ["wsl", "-e", "bcftools"]), ("Linux", ["bcftools"])):
            with self.subTest(system=system), patch.object(shared_configuration.platform, "system", return_value=system):
                settings = configuration.read_settings()

            self.assertEqual(settings["common"]["patient_preparation"]["normalizer"], expected)

    def test_profile_paths_are_independent_of_working_directory(self):
        with tempfile.TemporaryDirectory() as temporary:
            profile = Path(temporary) / "profile.yaml"
            profile.write_text('study:\n  as_of: "2026-10-23"\ndata:\n  root: "data"\n  local_manifest: "pins.yaml"\n'
                               'common: "shared.yaml"\n', encoding="utf-8")
            (profile.parent / "shared.yaml").write_text('patients:\n  sources:\n    - name: cases\n      kind: github_release\n'
                               '      repository: owner/repository\n      files: [cases.zip]\n', encoding="utf-8")
            with patch.object(configuration, "_profile_path", return_value=profile):
                settings = configuration.read_settings()
            self.assertEqual(settings["study_date"], date(2026, 10, 23))
            self.assertEqual(settings["data_root"], profile.parent / "data")
            self.assertEqual(settings["cache_manifest"], profile.parent / "pins.yaml")
            self.assertEqual(settings["common"]["patient_sources"][0]["files"], ["cases.zip"])

    def test_missing_shared_profile_is_a_configuration_error(self):
        with patch.object(configuration, "_load_profile", return_value={"study": {"as_of": "2026-10-23"}, "data": {"root": "../data"}}):
            with self.assertRaises(ValueError) as caught:
                configuration.read_settings()
        self.assertEqual(caught.exception.args[0]["code"], "profile_invalid_common")
