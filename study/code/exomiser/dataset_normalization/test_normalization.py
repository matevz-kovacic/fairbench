"""
Unit: exomiser.dataset_normalization.test_normalization
Layer: Tests
Purpose: Check format dispatch and refusal of unsupported inputs.
Contract: Use public normalization calls with clean acquisition descriptors.
          Check data-dependent dispatch, multiple derived outputs and no mutation.
          These tests do not certify any native conversion implementation.
"""

import copy
import unittest
from pathlib import Path
from unittest.mock import patch

from . import normalize, relational, variants


class NormalizationTests(unittest.TestCase):
    def test_same_procedure_serves_both_relational_components(self):
        original = {"artifacts": [
            {"role": "relational", "format": "h2-pagestore", "component": "phenotype", "release": "2309"},
            {"role": "relational", "format": "h2-pagestore", "component": "hg38", "release": "1902"},
        ]}
        before = copy.deepcopy(original)

        with patch.object(relational, "upgrade", side_effect=lambda artifact, engine, workspace: [artifact]) as worker:
            normalized = normalize(original | {"interval": {}}, {}, {"work": Path("work")})

        self.assertEqual(worker.call_count, 2)
        self.assertEqual(original, before)
        self.assertEqual(normalized["artifacts"], before["artifacts"])

    def test_legacy_variants_can_produce_both_variants_and_clinvar(self):
        original = {"artifacts": [{"role": "variants", "format": "exomiser-legacy"}]}
        outputs = [{"role": "variants"}, {"role": "clinvar"}]

        with patch.object(variants, "migrate", return_value=outputs):
            normalized = normalize(original | {"interval": {}}, {}, {"work": Path("work")})

        self.assertEqual(normalized["artifacts"], outputs)

    def test_unknown_format_is_not_assumed_native_compatible(self):
        original = {"artifacts": [{"role": "network", "format": "unknown", "release": "2602"}]}

        with self.assertRaises(ValueError) as caught:
            normalize(original | {"interval": {}}, {}, {"work": Path("work")})

        self.assertEqual(caught.exception.args[0]["code"], "normalization_format_unsupported")

