"""Signed evidence joins must match the native normalizer, including exclusions."""
from copy import deepcopy
import json
from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0,'/opt/analysis')
import lirical_components as proof
from lirical.measurement import cohort_policy


class LiricalComponentsTests(unittest.TestCase):
    def test_signed_queries_and_conservative_reference_union(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder=Path(tmp)
            gene=folder/'genes.tsv'; hpo=folder/'phenotype.hpoa'
            gene.write_text('ncbi_gene_id\tdisease_id\tassociation_type\tsource\n1\tOMIM:123456\tMENDELIAN\tHPO\n',encoding='utf-8')
            hpo.write_text('# whole-line comment\ndatabase_id\thpo_id\tqualifier\treference\taspect\n'
                'OMIM:123456\tHP:0000001\t\tPMID:12\tP\n'
                'OMIM:123456\tHP:0000002\t\tPMID:12;unknown#suffix\tP\n'
                'OMIM:123456\tHP:0000003\tNOT\tPMID:12\tP\n',encoding='utf-8')
            mapping,support,terms=proof.source_profiles(gene,hpo)
            pairs=proof.pd.DataFrame([dict(patient_id='p',publication_cluster='PMID:12',top1_credit_baseline=0,dataset_id_baseline='b')])
            frame=proof.pd.DataFrame([dict(patient_id='p',dataset_id='f',top1_credit=1,diagnostics=json.dumps(dict(
                expected_gene=dict(entrez_id='1'),native_inputs=dict(observedPhenotypicFeatures=['HP:0000001'],
                    excludedPhenotypicFeatures=['HP:0000002']))))])
            cases,queries,witnesses=proof.prepare_queries(frame,pairs,mapping,support,terms,{'p'})
            self.assertEqual(cases.iloc[0].category,'some_exclusive')
            self.assertEqual(cases.iloc[0].exclusive_source_assertions,1)
            self.assertEqual(queries,[('p','OMIM:123456','observed','HP:0000001'),('p','OMIM:123456','excluded','HP:0000002')])
            self.assertFalse(witnesses['p'][('OMIM:123456','HP:0000002')])
            bad=frame.copy(); d=json.loads(bad.at[0,'diagnostics']); del d['native_inputs']['excludedPhenotypicFeatures']
            bad.at[0,'diagnostics']=json.dumps(d)
            with self.assertRaisesRegex(ValueError,'both phenotype signs'):
                proof.prepare_queries(bad,pairs,mapping,support,terms,{'p'})

    def test_conflict_exclusion_preserves_source_and_other_patients(self):
        known=dict(patient_id=cohort_policy.PATIENT,source_sha256=cohort_policy.SOURCE_SHA256,
                   hpo_ids=['HP:0001655'],excluded_hpo_ids=['HP:0001631'],exclusion='')
        rows=[known,dict(patient_id='other')]; before=deepcopy(rows)
        result=cohort_policy.apply(rows)
        self.assertEqual(rows,before)
        self.assertEqual(result[0]['exclusion'],'exclude_signed_input_conflict_at_baseline')
        self.assertEqual(result[1],rows[1])
        known['source_sha256']='different'
        with self.assertRaisesRegex(ValueError,'no longer matches'):cohort_policy.apply(rows)
        with self.assertRaisesRegex(ValueError,'missing or duplicated'):cohort_policy.apply([rows[1]])


if __name__=='__main__':unittest.main()
