"""Regression fixtures for the deferred audit defects, not frozen-data rewrites."""

from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import unittest
import tempfile

from common import files
from common.fingerprints import inventory
from container_storage import capacity


class HardeningTests(unittest.TestCase):
    def test_unreachable_anchor_fails_without_looping(self):
        with patch.object(Path, "exists", return_value=False):
            with self.assertRaisesRegex(ValueError, "accessible filesystem ancestor"):
                files.require_space(Path.cwd() / "unreachable")
            layout = SimpleNamespace(project=Path.cwd(), data=Path.cwd(), results=Path.cwd())
            with self.assertRaisesRegex(RuntimeError, "accessible filesystem ancestor"):
                capacity.check("prepare", layout)


    def test_fingerprint_includes_shared_imports_and_configuration(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        tmp_path = Path(temporary.name)
        for name in ("common/hpo", "configs", "patients"):
            (tmp_path / name).mkdir(parents=True)
        sources = {"common/files.py": "pass\n", "common/hpo/terms.json": "{}",
                   "configs/manifest.yaml": "version: 1\n", "patients/input.py": "pass\n"}
        for name, value in sources.items():
            (tmp_path / name).write_text(value)
        before = inventory(tmp_path, ("patients",))
        assert set(before) == set(sources)
        for name in sources:
            path = tmp_path / name
            path.write_text(sources[name] + "\n")
            after = inventory(tmp_path, ("patients",))
            assert [key for key in after if after[key] != before[key]] == [name]
            path.write_text(sources[name])
        (tmp_path / "common/test_example.py").write_text("pass\n")
        assert inventory(tmp_path, ("patients",)) == before
        with self.assertRaisesRegex(ValueError, "Missing fingerprint source"):
            inventory(tmp_path, ("missing",))
