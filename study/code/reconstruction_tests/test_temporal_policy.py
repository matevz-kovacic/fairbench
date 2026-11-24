"""Source evidence controls date decisions before system-specific scheduling."""
from copy import deepcopy
from datetime import date
import importlib.util
import json
from pathlib import Path
import unittest

HERE = Path(__file__).resolve().parents[1]
BASE = HERE/"overlays" if (HERE/"overlays").is_dir() else HERE


def module(name,path):
    spec=importlib.util.spec_from_file_location(name,path)
    value=importlib.util.module_from_spec(spec)
    spec.loader.exec_module(value)
    return value


policy=module("temporal_policy",BASE/"patients/temporal_policy.py")
planning=module("temporal_planning",BASE/"measurements/planning.py")


class TemporalPolicyTests(unittest.TestCase):
    def setUp(self):
        self.patient=dict(patient_id="p",source_sha256="a"*64,assembly="hg38",exclusion="",diseases=[],
            publication=dict(date="2024-04-01",lower="2024-04-01",upper="2024-04-01"),
            phenotypes=[{"id":"HP:1","excluded":True}],
            novelty=dict(stratum="known_association",gene_status="known",association_status="known",
                         disease_status="known",basis="curated_evidence",evidence_id="b"*64))
        self.rule=dict(patient_id="p",source_sha256="a"*64,original_date="2024-04-01",corrected_date="2023-06-01",
            disposition="correct_known_public_reference_date",reason="Earlier report verified",evidence="Source citation")
        self.intervals=[dict(id="old",assembly="hg38",start_inclusive="2023-01-01"),
                        dict(id="new",assembly="hg38",start_inclusive="2024-01-01")]

    def test_correct_before_selecting_baseline(self):
        original=deepcopy(self.patient)
        corrected=policy.apply([self.patient],[self.rule])
        plan=planning.build(corrected,self.intervals,date(2025,1,1))
        self.assertEqual(plan["jobs"][0]["dataset_id"],"old")
        self.assertEqual(self.patient,original)
        self.assertEqual(corrected[0]["phenotypes"],original["phenotypes"])
        self.assertEqual(corrected[0]["publication"]["date"],"2023-06-01")
        self.assertEqual(corrected[0]["publication"]["original_catalogue_record"],original["publication"])
        self.assertEqual(corrected[0]["novelty"],original["novelty"])

    def test_source_mismatch_rejected(self):
        self.patient["source_sha256"]="c"*64
        with self.assertRaisesRegex(ValueError,"source identity"):
            policy.apply([self.patient],[self.rule])

    def test_fresh_metadata_drift_rejected(self):
        self.patient["publication"]["date"]="2024-04-02"
        with self.assertRaisesRegex(ValueError,"metadata disagrees"):
            policy.apply([self.patient],[self.rule])

    def test_noninvariant_uncertainty_is_excluded_per_system(self):
        self.rule.update(disposition="exclude_temporal_comparison_if_noninvariant",lower="2023-06-01",upper="2024-04-01")
        rows=policy.apply([self.patient],[self.rule])
        plan=planning.build(rows,self.intervals,date(2025,1,1))
        self.assertEqual(plan["exclusions"][0]["reason"],"publication_date_spans_dataset_boundary")
        invariant=planning.build(rows,[self.intervals[0]],date(2025,1,1))
        self.assertEqual(len(invariant["jobs"]),1)
        self.assertEqual(rows[0]["novelty"],self.patient["novelty"])

    def test_missing_adjudicated_patient_rejected(self):
        with self.assertRaisesRegex(ValueError,"absent from"):
            policy.apply([],[self.rule])

    def test_date_decisions_keep_the_discovery_assessment(self):
        # A date decision is not a discovery decision: the reviewed assessment
        # reaches scheduling unchanged under either kind of rule.
        for disposition,bounds in (("correct_known_public_reference_date",{}),
                                   ("exclude_temporal_comparison_if_noninvariant",dict(lower="2023-06-01",upper="2024-04-01"))):
            with self.subTest(disposition=disposition):
                rule=dict(self.rule,disposition=disposition,**bounds)
                row=policy.apply([deepcopy(self.patient)],[rule])[0]
                self.assertEqual(row["novelty"],self.patient["novelty"])
                self.assertEqual(row["publication"]["date_basis"],"source_adjudication")
                job=planning.build([row],[self.intervals[0]],date(2025,1,1))["jobs"][0]
                self.assertEqual(job["novelty_stratum"],"known_association")
                self.assertEqual(job["gene_status_at_publication"],"known")
                self.assertEqual(job["novelty_basis"],"curated_evidence")
                self.assertEqual(job["novelty_evidence_id"],"b"*64)

    def test_packaged_decisions_carry_dates_only(self):
        decisions=json.loads((BASE/"patients/temporal-decisions.json").read_text(encoding="utf-8"))["decisions"]
        allowed={"patient_id","source_sha256","original_date","corrected_date","lower","upper","disposition","reason","evidence"}
        self.assertTrue(decisions)
        self.assertEqual(len({rule["patient_id"] for rule in decisions}),len(decisions))
        for rule in decisions:
            self.assertLessEqual(set(rule),allowed)
            self.assertIn(rule["disposition"],("correct_known_public_reference_date","exclude_temporal_comparison_if_noninvariant"))


if __name__ == "__main__":
    unittest.main()
