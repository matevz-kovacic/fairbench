"""A provenance label cannot substitute for exact native scoring evidence."""
import json
from pathlib import Path
import sys
import tempfile
import unittest

sys.path[:0]=['/opt/audit','/opt/analysis']
import pandas as pd
import proof_verify as proof


class NativeProofTests(unittest.TestCase):
    def test_lirical_sign_and_score_must_match_full_diagnostic_output(self):
        component=pd.DataFrame([dict(patient_id='p',disease_id='OMIM:1',query_sign='excluded',
            query_hpo_id='HP:1',match_type='EXACT_MATCH',matching_hpo_id='HP:1',likelihood_ratio=0.25)])
        result=dict(analysisResults=[dict(diseaseId='OMIM:1',observedPhenotypicFeatures=[],
            excludedPhenotypicFeatures=[dict(query='HP:1',matchType='EXACT_MATCH',match='HP:1',lr=0.25)])])
        self.assertEqual(proof.lirical_parity('p',json.dumps(result),component)['components_compared'],1)
        result['analysisResults'][0]['excludedPhenotypicFeatures'][0]['lr']=0.5
        with self.assertRaisesRegex(ValueError,'mismatch'):proof.lirical_parity('p',json.dumps(result),component)
        with self.assertRaisesRegex(ValueError,'No full-output'):
            proof.lirical_parity('different-patient',json.dumps(result),component)
        with self.assertRaisesRegex(ValueError,'Duplicate'):
            proof.lirical_parity('p',json.dumps(result),pd.concat([component,component]))

    def test_exomiser_model_and_term_values_are_checked_separately(self):
        component=pd.DataFrame([dict(patient_id='p',disease_id='OMIM:1',model_score=0.5,
            query='HP:1',match='HP:2',lcs='HP:3',ic=2.,simj=0.25,term_score=0.75)])
        term=dict(query=dict(id='HP:1'),match=dict(id='HP:2'),lcs=dict(id='HP:3'),ic=2.,simj=0.25,score=0.75)
        evidence=dict(model=dict(organism='HUMAN',disease=dict(diseaseId='OMIM:1')),score=0.5,bestPhenotypeMatches=[term])
        result=dict(geneIdentifier=dict(entrezId='1'),priorityResults=dict(HIPHIVE_PRIORITY=dict(phenotypeEvidence=[evidence])))
        self.assertEqual(proof.exomiser_parity('p','1',json.dumps(result),component)['components_compared'],1)
        term['score']=0.7
        with self.assertRaisesRegex(ValueError,'term mismatch'):proof.exomiser_parity('p','1',json.dumps(result),component)
        evidence['score']=0.6
        with self.assertRaisesRegex(ValueError,'model score'):proof.exomiser_parity('p','1',json.dumps(result),component)
        self.assertFalse(proof.exomiser_parity('p','2',json.dumps(result),component)['causal_gene_in_full_output'])

    def test_output_hash_and_completion_are_required(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder=Path(tmp);data=folder/'data.csv';data.write_text('x\n1\n')
            receipt=dict(status='passed',outputs={'data.csv':proof.native.sha(data)})
            proof.native.save_json(folder/'verification.json',receipt)
            proof.checked_report(folder)
            data.write_text('x\n2\n')
            with self.assertRaisesRegex(ValueError,'changed'):proof.checked_report(folder)
            receipt['status']='running';proof.native.save_json(folder/'verification.json',receipt)
            with self.assertRaisesRegex(ValueError,'Unverified'):proof.checked_report(folder)

    def test_reported_ratio_is_the_native_value_and_not_its_printed_rounding(self):
        # LIRICAL writes 3.2823875404796876. The supplement prints sixteen
        # significant digits; that text parses to the next double, which a
        # fresh run never returns, so testing it would always fail.
        self.assertEqual(format(proof.NAV3_LIKELIHOOD_RATIO,'.16g'),'3.282387540479688')
        self.assertNotEqual(proof.NAV3_LIKELIHOOD_RATIO,float('3.282387540479688'))
        with tempfile.TemporaryDirectory() as tmp:
            path=Path(tmp)/'native-source-witnesses.csv'
            text='likelihood_ratio'+chr(10)+'3.2823875404796876'+chr(10)
            path.write_text(text,encoding='utf-8',newline=chr(10))
            read=pd.read_csv(path,keep_default_na=False,float_precision='round_trip')
            self.assertEqual(float(read.iloc[0].likelihood_ratio),proof.NAV3_LIKELIHOOD_RATIO)
            proof.native.save_csv(Path(tmp)/'saved.csv',read)
            self.assertEqual((Path(tmp)/'saved.csv').read_bytes(),text.encode('utf-8'))


if __name__=='__main__':unittest.main()
