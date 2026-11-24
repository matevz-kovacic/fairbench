"""The native command and consumed input must preserve explicit patient signs."""
import copy
from pathlib import Path
from types import SimpleNamespace
import unittest
from .measurement import input_audit, native


class SignedInputTest(unittest.TestCase):
    def setUp(self):
        self.patient = SimpleNamespace(patient_id="case", hpo_ids=("HP:0001250",),
            excluded_hpo_ids=("HP:0004322",), sex="FEMALE", assembly="hg38", vcf=Path("input.vcf"))
        self.snapshot = SimpleNamespace(directory=Path("data"), variants=Path("variants"), clinvar=Path("clinvar"))
        self.engine = SimpleNamespace(jar=Path("lirical.jar"))
        self.settings = dict(java_memory_gb=1, transcripts="REFSEQ", parallelism=1, validation_policy="LENIENT")
        self.expected = dict(patient_id="case", validation_policy="LENIENT",
            source_observed=["HP:0001250"], source_excluded=["HP:0004322"], has_errors=False, has_warnings=False,
            issues=[], native_analysis_data={"observedPhenotypicFeatures": [{"id":"HP:0001250"}],
                                            "excludedPhenotypicFeatures": [{"id":"HP:0004322"}]})

    def test_native_command_passes_both_signs_and_omits_empty_negative_option(self):
        command = native.command(self.patient, self.snapshot, self.engine, self.settings, Path("out"))
        self.assertEqual(command[command.index("--observed-phenotypes")+1], "HP:0001250")
        self.assertEqual(command[command.index("--negated-phenotypes")+1], "HP:0004322")
        self.patient.excluded_hpo_ids = ()
        self.assertNotIn("--negated-phenotypes", native.command(self.patient, self.snapshot, self.engine, self.settings, Path("out")))

    def test_native_absence_loss_or_sign_flip_fails_the_result_gate(self):
        actual = self.expected["native_analysis_data"]
        input_audit.validate(self.patient, self.expected, actual, "LENIENT")
        for change in ("drop", "flip", "missing"):
            broken = copy.deepcopy(actual)
            if change == "missing":
                del broken["excludedPhenotypicFeatures"]
            else:
                broken["excludedPhenotypicFeatures"] = []
                if change == "flip":
                    broken["observedPhenotypicFeatures"].append({"id":"HP:0004322"})
            with self.assertRaises(ValueError):
                input_audit.validate(self.patient, self.expected, broken, "LENIENT")

    def test_wrong_signed_input_expectation_is_rejected(self):
        expected = {**self.expected, "source_excluded": []}
        with self.assertRaisesRegex(ValueError, "different signed input"):
            input_audit.validate(self.patient, expected, expected["native_analysis_data"], "LENIENT")


if __name__ == "__main__":
    unittest.main()
