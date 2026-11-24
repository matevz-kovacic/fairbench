"""Endpoint membership and native participation are separate from accuracy effects."""
import sys
sys.path.insert(0,'/opt/analysis')
import pandas as pd
import unittest
import fresh_review as review
import json
import sqlite3
import tempfile
from pathlib import Path
from test_fresh_analysis import fixture


class ReviewTests(unittest.TestCase):
    def test_unknown_provenance_is_never_an_unexposed_control(self):
        cases=pd.DataFrame([
            dict(support_group='source_version_unresolved',native_profile_pairs=2,exclusive_source_pairs=0),
            dict(support_group='exclusive_recorded_support_present',native_profile_pairs=2,exclusive_source_pairs=1),
            dict(support_group='exclusive_recorded_support_present',native_profile_pairs=2,exclusive_source_pairs=2),
            dict(support_group='no_own_support_traced',native_profile_pairs=2,exclusive_source_pairs=0)])
        self.assertEqual(list(review.groups(cases,'exomiser')),['source_unresolved','some_exclusive','all_exclusive','none_exclusive_recorded'])

    def test_trajectory_membership_stays_at_final_classification(self):
        pairs=pd.DataFrame(dict(patient_id=['a','b']))
        cases=pd.DataFrame([dict(patient_id=p,publication=p,baseline_top1=0,final_top1=1,endpoint_group=g)
                            for p,g in [('a','some_exclusive'),('b','none_exclusive_recorded')]])
        frame=pd.DataFrame([dict(patient_id=p,dataset_id=s,dataset_date=d,top1_credit=v)
            for s,d,v in [('j','2026-01-08',0),('f','2026-09-03',1)] for p in ['a','b']])
        rows=review.fixed_groups(pairs,frame,cases,'phrank')
        self.assertEqual(len(rows),4)
        self.assertEqual({r['cohort_n'] for r in rows},{2})
        self.assertEqual({(r['dataset_id'],r['category']) for r in rows},
                         {(s,g) for s in ('j','f') for g in ('some_exclusive','none_exclusive_recorded')})

    def test_signed_and_ancestor_matches_are_retained(self):
        lir=dict(native_causal_gene_records=[dict(diseaseId='D',excludedPhenotypicFeatures=[
            dict(query='child',match='ancestor')],observedPhenotypicFeatures=[])])
        keys,status=review.full_output_keys(lir,'lirical')
        self.assertEqual(keys,{('D','child','ancestor','excluded')})
        self.assertEqual(status,'native_phenotype_trace_present')
        self.assertEqual(review.full_output_keys(dict(native_causal_gene_records=[{}]),'exomiser')[1],
                         'phenotype_trace_not_emitted')
        with self.assertRaisesRegex(ValueError,'not retained'):review.full_output_keys({},'exomiser')

    def test_complete_synthetic_review_and_tamper_detection(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);main=review.main
            for system in main.SYSTEMS:
                directory=fixture(root/'results/native/main'/system/'run',system)
                with sqlite3.connect(directory/'results.sqlite') as db:
                    rows=db.execute('select patient_id,dataset_id,outcome,diagnostics from results').fetchall()
                    for pid,state,outcome,payload in rows:
                        diag=json.loads(payload)
                        diag['candidate_policy']={'phrank':'snapshot_annotated_genes','phen2disease':'snapshot_disease_associated_genes'}.get(system,'other')
                        if system in ('exomiser','lirical'):
                            fingerprint='a'*64;folder=directory/'variant-audits'/state/fingerprint;folder.mkdir(parents=True,exist_ok=True)
                            raw=folder/'records.tsv';raw.write_text('synthetic raw record\n')
                            stores={kind:dict(sha256='b'*64,name=kind) for kind in ('alleles','clinvar')}
                            main.save_json(folder/'manifest.json',dict(status='passed',identity=dict(stores=stores),output_sha256=main.sha(raw)))
                            diag['variant_resource_audit']=dict(audit_fingerprint=fingerprint,stores=stores,record_sha256=main.sha(raw),
                                normalized_causal_variants=[dict(chrom='1',pos=1,ref='A',alt='G',assembly='GRCh38',store=kind,
                                    present=False,payload_sha256='',native_record_text='') for kind in stores])
                            diag['native_causal_gene_records']=[] if outcome=='not_ranked' else [{}]
                        db.execute('update results set diagnostics=? where patient_id=? and dataset_id=?',(json.dumps(diag),pid,state))
                pairs,frame,*_=main.read_native(directory,system)
                if system in ('exomiser','lirical'):
                    folder=root/'results/source-components'/system;snapshots=[]
                    for state in ('s0','s1'):
                        cases=[]
                        for p in pairs.itertuples():
                            cases.append(dict(patient_id=p.patient_id,publication=p.publication_cluster,dataset_id=state,
                                baseline_top1=p.top1_credit_baseline,final_top1=p.top1_credit_latest,
                                support_group='no_own_support_traced',native_profile_pairs=1,exclusive_source_pairs=0,
                                category='none_exclusive_recorded',source_assertions=1))
                        main.save_csv(folder/state/'cases.csv',cases)
                        columns=['patient_id','disease_id','query','match','query_hpo_id','matching_hpo_id','query_sign','exclusive']
                        main.save_csv(folder/state/'native-source-witnesses.csv',pd.DataFrame(columns=columns))
                        snapshots.append(dict(dataset_id=state,outputs={'cases.csv':main.sha(folder/state/'cases.csv')}))
                    main.save_json(folder/'verification.json',dict(status='passed',snapshots=snapshots))
                else:
                    folder=root/'results/source-proof/profiles';cases=pairs.copy();cases['category']='none_exclusive'
                    main.save_csv(folder/f'cases-{system}.csv',cases)
            folder=root/'results/source-proof/profiles'
            main.save_json(folder/'verification.json',dict(status='passed',outputs={p.name:main.sha(p) for p in folder.glob('*.csv')}))
            result=review.run(root,root/'output')
            self.assertEqual(result['status'],'passed')
            self.assertEqual(review.verify(root,root/'output')['status'],'passed')
            summaries=pd.read_csv(root/'output/baseline-annotated-sensitivity.csv')
            self.assertEqual(set(summaries.system),set(main.SYSTEMS))
            (root/'output/endpoint-groups.csv').write_text('tampered')
            with self.assertRaisesRegex(ValueError,'outputs changed'):review.verify(root,root/'output')


if __name__=='__main__':unittest.main()
