"""
Unit: exomiser.adapters.test_inspection
Layer: Tests
Purpose: Reject incomplete or ambiguous native inspection evidence.
Contract: Temporary logs only; exact completion counts and unique table identities.
"""

import tempfile
import unittest
from pathlib import Path

from . import inspection


class InspectionEvidenceTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.log = Path(directory.name) / "tables.log"
        self.table = "TABLE\tGENES\t5\tabc:def\tID,SYMBOL\tINTEGER,VARCHAR\n"

    def test_complete_table_count_is_accepted(self):
        self.log.write_text(self.table + "COMPLETE\t1\n")
        self.assertEqual(inspection.table_report(self.log)["GENES"]["rows"], 5)

    def test_partial_count_cannot_match_prefix_of_complete_count(self):
        self.log.write_text(self.table + "COMPLETE\t10\n")

        with self.assertRaises(ValueError):
            inspection.table_report(self.log)

    def test_duplicate_table_cannot_replace_earlier_evidence(self):
        self.log.write_text(self.table * 2 + "COMPLETE\t1\n")

        with self.assertRaises(ValueError):
            inspection.table_report(self.log)


class RetainedPropertyTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.keys = self.root / "keys"
        self.keys.write_text("EXAC_AFR\tEXAC_AFR\tfrequency\nGNOMAD_G_AFR\tGNOMAD_G_AFR\tfrequency\n")
        self.source = self.root / "source"
        self.target = self.root / "target"
        self.comparison = {"records": 3, "retained_legacy_keys": [], "declared_differences": [
            {"kind": "declared_absent_by_format", "source": "EXAC_AFR"},
        ]}
        self.write(self.source, {"EXAC_AFR": "a", "MCAP": "b", "GNOMAD_G_AFR": "c"})

    def write(self, path, values):
        path.write_text("".join("PROPERTY\t" + key + "\t1\t" + digest * 64 + "\n" for key, digest in values.items())
                        + "PROPERTIES_COMPLETE\t3\t" + str(len(values)) + "\n")

    def test_supported_values_can_move_to_typed_fields(self):
        self.write(self.target, {"EXAC_AFR": "a", "MCAP": "b"})
        report = inspection.retained_properties(self.source, self.target, self.keys, self.comparison)
        self.assertEqual(set(report["properties"]), {"EXAC_AFR", "MCAP"})

    def test_unsupported_values_must_survive_even_if_converter_never_mentions_them(self):
        for kept in ({"EXAC_AFR": "a"}, {"MCAP": "b"}):
            with self.subTest(kept=kept):
                self.write(self.target, kept)
                with self.assertRaisesRegex(ValueError, "retained_properties_lost"):
                    inspection.retained_properties(self.source, self.target, self.keys, self.comparison)

    def test_retained_values_cannot_change_or_be_invented(self):
        for values in ({"EXAC_AFR": "a", "MCAP": "d"}, {"EXAC_AFR": "a", "MCAP": "b", "INVENTED": "e"}):
            with self.subTest(values=values):
                self.write(self.target, values)
                with self.assertRaisesRegex(ValueError, "retained_properties_changed"):
                    inspection.retained_properties(self.source, self.target, self.keys, self.comparison)

