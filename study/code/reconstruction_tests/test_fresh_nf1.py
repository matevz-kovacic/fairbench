"""Separate archive identity, cohort accounting and causal interpretation."""
import importlib.util
import json
from pathlib import Path
import sys
import unittest

from test_fresh_analysis import fresh
sys.modules['fresh_analysis']=fresh
HERE=Path(__file__).resolve().parents[1]
path=HERE/'fresh_nf1.py' if (HERE/'fresh_nf1.py').exists() else HERE/'analysis/fresh_nf1.py'
spec=importlib.util.spec_from_file_location('fresh_nf1',path)
nf1=importlib.util.module_from_spec(spec);spec.loader.exec_module(nf1)


def resource(g,p,variant,whitelist=False):
    items=[]
    for kind,release in [('hg38',g),('phenotype',p)]:
        component=release+'_'+kind
        members={component+'_genome.db':{'sha256':'fixed-genome'},component+'_variants.mv.db':{'sha256':variant}}
        if kind=='phenotype':members={component+'.h2.db':{'sha256':p}}
        if whitelist and kind=='hg38':members[component+'_clinvar_whitelist.tsv.gz']={'sha256':'whitelist'}
        items.append(dict(component=component,sha256=release,members=members))
    return json.dumps(dict(acquisition=dict(archives=items)))


class Nf1Tests(unittest.TestCase):
    def test_relabelled_archive_is_not_a_changed_variant_and_membership_is_fixed(self):
        ids=['PMID_29290338_P1','PMID_29290338_P2']
        pair=fresh.pd.DataFrame([dict(patient_id=p,gene_symbol='NF1') for p in ids])
        records=fresh.pd.DataFrame([dict(patient_id=p,dataset_id='s'+str(i),dataset_date=f'201{i}-01-01',
            outcome='ranked',correct_gene_rank=10 if i<2 else 1,candidate_count=20,top1_credit=0. if i<2 else 1.)
            for i in range(3) for p in ids])
        states=fresh.pd.DataFrame([dict(dataset_id='s'+str(i),status=resource(str(i),'same','old' if i<2 else 'new',i==2)) for i in range(3)])
        result=nf1.calculate(pair,records,states)
        unchanged=[r for r in result['nf1-member-comparison'] if r['dataset_id']=='s1' and r['member']=='variants.mv.db']
        self.assertFalse(unchanged[0]['changed'])
        self.assertEqual(result['nf1-resource-trajectory'][-1]['first_positive_credit_cases'],2)
        self.assertTrue(result['nf1-resource-trajectory'][-1]['first_whitelist_release'])
        self.assertEqual(result['nf1-all-steps'][-1]['net_credit_change'],2.)
        with self.assertRaisesRegex(ValueError,'Changing NF1 membership'):
            nf1.calculate(pair,records.iloc[1:],states)


if __name__=='__main__':unittest.main()
