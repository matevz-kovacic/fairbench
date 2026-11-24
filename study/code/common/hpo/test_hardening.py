"""Repeated obsolete assertions must not reactivate an ontology term."""

import unittest
import tempfile
from pathlib import Path

from .ontology import read


class HardeningTests(unittest.TestCase):
    def test_repeated_obsolete_true_is_still_obsolete(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        tmp_path = Path(temporary.name)
        path = tmp_path / "hp.obo"
        path.write_text("data-version: hp/releases/2026-01-01\n\n[Term]\nid: HP:0000001\n\n[Term]\nid: HP:0000002\n"
                        "is_a: HP:0000001\nis_obsolete: true\nis_obsolete: true\n")
        ontology = read(path)
        assert "HP:0000002" not in ontology.parents
