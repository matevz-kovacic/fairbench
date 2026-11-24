"""
Unit: exomiser.dataset_inspection.test_inspection
Layer: Tests
Purpose: Verify required inspection stages cannot be skipped or silently pass.
Contract: Substitute inspection workers only; no executable or real datasets.
"""

import unittest
import tempfile
from pathlib import Path
from unittest.mock import patch

from . import engine_tests, inspect, semantics
from ..adapters import native_tests


class InspectionTests(unittest.TestCase):
    def test_semantic_failure_stops_before_engine_execution(self):
        error = ValueError("lost historical information")

        with (
            patch.object(semantics, "compare", side_effect=error),
            patch.object(engine_tests, "run") as engine,
        ):
            with tempfile.TemporaryDirectory() as directory, self.assertRaises(ValueError) as caught:
                inspect({}, {}, {}, {"reports": Path(directory)})

        self.assertIs(caught.exception, error)
        engine.assert_not_called()

    def test_engine_failure_cannot_be_reported_as_success(self):
        error = ValueError("missing native output")

        with (
            patch.object(semantics, "compare", return_value={"coverage": "all"}),
            patch.object(engine_tests, "run", side_effect=error),
        ):
            with tempfile.TemporaryDirectory() as directory, self.assertRaises(ValueError) as caught:
                inspect({}, {}, {}, {"reports": Path(directory)})

        self.assertIs(caught.exception, error)


class NativeConfigurationTests(unittest.TestCase):
    def test_independent_component_versions_and_historical_support_files_are_configured(self):
        normalized = {
            "data_directory": "test-data",
            "interval": {"assembly": "hg38", "genome": {"release": "1805"}, "phenotype": {"release": "1711"}},
            "artifacts": [
                {"role": "network", "files": [{"name": "rw_string_9_05.gz"}, {"name": "rw_string_9_05_id2index.gz"}]},
                {"role": "support", "files": [{"name": "1805_hg38_clinvar_whitelist.tsv.gz"}]},
            ],
        }
        properties = native_tests._properties(normalized)
        self.assertIn("exomiser.hg38.data-version=1805\n", properties)
        self.assertIn("exomiser.phenotype.data-version=1711\n", properties)
        self.assertIn("exomiser.phenotype.random-walk-index-file-name=rw_string_9_05_id2index.gz\n", properties)
        self.assertIn("exomiser.hg38.variant-white-list-path=1805_hg38_clinvar_whitelist.tsv.gz\n", properties)
        self.assertNotIn("exomiser.hg19", properties)


class NativeOutputTests(unittest.TestCase):
    def _validate(self, log, proband="expected"):
        with tempfile.TemporaryDirectory() as directory:
            reports = Path(directory)
            (reports / "combined.jsonl").write_text('{"geneSymbol":"GENE1"}\n', encoding="utf-8")
            path = reports / "engine.log"
            path.write_text(log, encoding="utf-8")
            job = {"name": "combined", "proband": proband,
                   **{key: "fixture" for key in ("sample_sha256", "vcf_sha256", "analysis_sha256", "properties_sha256")}}
            return native_tests.validate(job, {"log": str(path), "exit": 0}, {"reports": reports})

    def test_sql_error_rejects_an_otherwise_complete_successful_output(self):
        with self.assertRaisesRegex(ValueError, "native_logged_error"):
            self._validate('2026-10-24 ERROR 1 --- [main] dao: Column "VARIATION_ID" not found\n'
                           'Analysed sample expected with 1 genes containing 2 filtered variants\n')

    def test_completion_for_another_patient_is_rejected(self):
        with self.assertRaisesRegex(ValueError, "native_output_incomplete"):
            self._validate('Analysed sample other with 1 genes containing 2 filtered variants\n')

    def test_filter_statistics_and_omitted_zero_scores_are_valid(self):
        result = self._validate('2026-10-24 INFO FAILED_VARIANT_FILTER: pass=2 fail=0\n'
                                'Analysed sample expected with 1 genes containing 2 filtered variants\n')
        self.assertEqual(result["genes"], 1)

