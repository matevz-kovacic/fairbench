"""Regression checks for explicit absence, sign loss and legacy-input refusal."""
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from . import inputs, phenotypes


class PhenotypeSignsTest(unittest.TestCase):
    def test_absence_is_distinct_from_unmentioned_and_duplicates_are_deduplicated(self):
        packet = {"phenotypicFeatures": [
            {"type": {"id": "HP:0001250"}},
            {"type": {"id": "HP:0004322"}, "excluded": True},
            {"type": {"id": "HP:0004322"}, "excluded": True}]}
        self.assertEqual(phenotypes.extract(packet), (["HP:0001250"], ["HP:0004322"]))

    def test_invalid_flags_and_contradictory_signs_are_not_guessed(self):
        for feature in ({"type": {"id": "HP:0001250"}, "excluded": "false"},
                        {"type": {"id": "HP:0001250"}, "negated": True}):
            with self.assertRaises(ValueError):
                phenotypes.extract({"phenotypicFeatures": [feature]})
        with self.assertRaisesRegex(ValueError, "Contradictory"):
            phenotypes.extract({"phenotypicFeatures": [
                {"type": {"id": "HP:0001250"}},
                {"type": {"id": "HP:0001250"}, "excluded": True}]})

    def test_old_patient_is_not_equivalent_to_explicit_empty_negative_list(self):
        with self.assertRaisesRegex(ValueError, "Legacy"):
            phenotypes.signed({"hpo_ids": ["HP:0001250"]})
        self.assertEqual(phenotypes.signed({"hpo_ids": ["HP:0001250"], "excluded_hpo_ids": []}),
                         (["HP:0001250"], []))

    def test_negative_term_changes_input_identity_without_changing_positive_query(self):
        patient = {"hpo_ids": ["HP:0001250"], "excluded_hpo_ids": []}
        before = phenotypes.evidence(patient, uses_negatives=False, reason="test")
        after = phenotypes.evidence({**patient, "excluded_hpo_ids": ["HP:0004322"]}, uses_negatives=False, reason="test")
        self.assertNotEqual(before["signed_input_sha256"], after["signed_input_sha256"])
        self.assertEqual(before["source_observed_hpo_ids"], after["source_observed_hpo_ids"])
        self.assertEqual(after["negative_terms_not_used"], ["HP:0004322"])

    def test_prepared_vcf_handle_keeps_negative_features(self):
        patient = {"patient_id": "case", "assembly": "hg38", "sex": "FEMALE",
                   "hpo_ids": ["HP:0001250"], "excluded_hpo_ids": ["HP:0004322"]}
        handle = inputs._handle(patient, Path("patient.vcf"), Path("manifest.json"), {"vcf_sha256": "unchanged"})
        self.assertEqual(handle.excluded_hpo_ids, ("HP:0004322",))


if __name__ == "__main__":
    unittest.main()
