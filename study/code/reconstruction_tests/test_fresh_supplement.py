"""Fresh supplementary calculations, including wrong-donor and sign failures."""
import importlib.util
import json
from pathlib import Path
import sys
import tempfile
import unittest

from test_fresh_analysis import fixture, fresh
sys.modules['fresh_analysis']=fresh
HERE=Path(__file__).resolve().parents[1]
MODULE=HERE/'fresh_supplement.py' if (HERE/'fresh_supplement.py').is_file() else HERE/'analysis/fresh_supplement.py'
spec=importlib.util.spec_from_file_location('fresh_supplement',MODULE)
supplement=importlib.util.module_from_spec(spec);spec.loader.exec_module(supplement)


class FreshSupplementTests(unittest.TestCase):
    def test_full_synthetic_chain_and_recalculation(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            for system in fresh.SYSTEMS:fixture(root/'native'/system/'run',system)
            for i in range(4):
                fresh.save_json(root/'patients/prepared/inputs'/str(i)/'manifest.json',dict(patient_id=f'p{i}',
                    vcf_sha256=str(i)*64,background_sha256=str(i//2)*64,
                    background=dict(sample='donor'+str(i//2),population='P',superpopulation='S')))
            result=supplement.run(root/'native',root/'patients',root/'out',draws=100)
            self.assertEqual(result['status'],'passed')
            self.assertEqual(result['identity_candidate_patients'],4)
            self.assertEqual(supplement.verify(root/'native',root/'patients',root/'out')['status'],'passed')
            cohort=fresh.pd.read_csv(root/'out/exomiser/figure-concentration.csv')
            self.assertEqual(int(cohort.iloc[0].cases),4)
            donor=fresh.pd.read_csv(root/'out/exomiser/donor-sensitivity.csv')
            self.assertEqual(set(donor.donors),{2})
            self.assertEqual(float(donor.iloc[0].difference_pp),50.)
            # Matching a patient ID alone must not authorize a donor assignment.
            p=root/'patients/prepared/inputs/0/manifest.json';value=fresh.read_json(p)
            value['vcf_sha256']='wrong';fresh.save_json(p,value)
            with self.assertRaisesRegex(ValueError,'No preparation receipt'):
                supplement.run(root/'native',root/'patients',root/'changed',draws=100)

    def test_native_sanitizer_can_change_terms_but_not_silently(self):
        diag=dict(phenotype_input=dict(source_observed_hpo_ids=['HP:old'],source_excluded_hpo_ids=['HP:negative'],
            negative_terms_supported=True,native_expected=dict(has_errors=False,native_analysis_data=dict(
                observedPhenotypicFeatures=['HP:new'],excludedPhenotypicFeatures=[]))),
            native_inputs=dict(observedPhenotypicFeatures=['HP:new'],excludedPhenotypicFeatures=[]))
        frame=fresh.pd.DataFrame([dict(patient_id='p',diagnostics=json.dumps(diag))])
        self.assertEqual(supplement.signed_inputs(frame,'lirical')[0]['excluded_terms'],1)
        diag['native_inputs']['excludedPhenotypicFeatures']=['HP:unexpected']
        frame.at[0,'diagnostics']=json.dumps(diag)
        with self.assertRaisesRegex(ValueError,'independently sanitized'):
            supplement.signed_inputs(frame,'lirical')


if __name__=='__main__':unittest.main()
