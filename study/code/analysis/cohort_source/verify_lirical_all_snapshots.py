"""Separate whole-cohort source joins and accounting checks for every release."""
import csv,hashlib,json,math,re
from collections import defaultdict
from pathlib import Path
import pandas as pd
import numpy as np
P=Path(__file__).resolve().parent


def refs(value):
    result=set()
    for piece in re.split('[;,]',value):
        piece=piece.strip();m=re.fullmatch(r'PMID\s*:\s*(\d+)',piece,re.I)
        result.add('PMID:'+str(int(m.group(1))) if m else piece or 'UNKNOWN')
    return result


def main():
    plan=json.loads((P/'all-snapshots/plan.json').read_text())['systems']['lirical']
    records=pd.read_csv(P.parent/'corrected-analysis/lirical/records.csv',keep_default_na=False,float_precision='round_trip')
    pairs=pd.read_csv(P.parent/'corrected-analysis/lirical/pairs.csv',keep_default_na=False,float_precision='round_trip').set_index('patient_id')
    checked=0;group_checks=0;source_cases=0;baseline_overlap=0;endpoint_parity=0
    intervals=0;native_rows=0;worst_interval_difference=0.0
    for spec in plan['snapshots']:
        dataset=spec['dataset_id'];folder=P/'all-snapshots/lirical'/dataset
        assets={n:P/'all-snapshots/lirical-inputs'/(h+'-'+n) for n,h in spec['assets'].items()}
        for n,path in assets.items():assert hashlib.sha256(path.read_bytes()).hexdigest()==spec['assets'][n]
        mapping=pd.read_csv(assets['genes_to_disease.txt'],sep='\t',dtype=str,keep_default_na=False)
        mapping=mapping[mapping.disease_id.str.startswith('OMIM:')]
        disease_by_gene=mapping.groupby('ncbi_gene_id').disease_id.agg(set).to_dict()
        support=defaultdict(set);by_disease=defaultdict(set)
        with assets['phenotype.hpoa'].open(encoding='utf-8-sig') as stream:
            for r in csv.DictReader((x for x in stream if not x.startswith('#')),delimiter='\t'):
                if r['qualifier'] or r['aspect']!='P':continue
                support[r['database_id'],r['hpo_id']].update(refs(r['reference']));by_disease[r['database_id']].add(r['hpo_id'])
        saved=pd.read_csv(folder/'cases.csv',keep_default_na=False,float_precision='round_trip').set_index('patient_id')
        actual=records[records.dataset_id.eq(dataset)]
        source_keys={}
        for r in actual.to_dict('records'):
            pid=r['patient_id'];p=pairs.loc[pid];gene=str(json.loads(r['diagnostics'])['expected_gene']['entrez_id'])
            diseases=disease_by_gene.get('NCBIGene:'+gene,set())
            profile=[support[d,t] for d in diseases for t in by_disease[d]]
            source_keys[pid]={ (d,t):support[d,t]=={p.publication_cluster}
                              for d in diseases for t in by_disease[d] if p.publication_cluster in support[d,t] }
            exclusive=sum(s=={p.publication_cluster} for s in profile);any_own=sum(p.publication_cluster in s for s in profile)
            expected=('no_mapped_disease' if not diseases else 'no_phenotype_assertions' if not profile else
                'all_exclusive' if exclusive==len(profile) else 'some_exclusive' if exclusive else 'none_exclusive_recorded')
            s=saved.loc[pid]
            assert (s.category,s.exclusive_source_assertions,s.any_source_assertions)==(expected,exclusive,any_own),(dataset,pid)
            assert s.final_top1==r['top1_credit'] and s.baseline_top1==p.top1_credit_baseline
            source_cases+=bool(any_own);baseline_overlap+=bool(any_own and dataset==p.dataset_id_baseline);checked+=1
        native=pd.read_csv(folder/'native-components.tsv',sep='\t',keep_default_na=False,float_precision='round_trip')
        receipt=json.loads((folder/'native-components.json').read_text())
        assert hashlib.sha256((folder/'native-components.tsv').read_bytes()).hexdigest()==receipt['output_sha256']
        any_match=set();exclusive_match=set()
        allowed={'EXACT_MATCH','EXCLUDED_QUERY_TERM_PRESENT_IN_DISEASE','EXCLUDED_QUERY_TERM_EXCLUDED_IN_DISEASE',
                 'QUERY_TERM_PRESENT_BUT_EXCLUDED_IN_DISEASE','QUERY_TERM_SUBCLASS_OF_DISEASE_TERM','DISEASE_TERM_SUBCLASS_OF_QUERY'}
        for r in native.itertuples():
            native_rows+=1
            key=(r.disease_id,r.matching_hpo_id)
            if r.match_type not in allowed or key not in source_keys[r.patient_id]:continue
            any_match.add(r.patient_id)
            if source_keys[r.patient_id][key]:exclusive_match.add(r.patient_id)
        for pid,r in saved.iterrows():
            assert r.native_component_group==('exclusive_source_term' if pid in exclusive_match else
                'mixed_source_term' if pid in any_match else 'no_direct_source_witness')
        summary=pd.read_csv(folder/'summary.csv',keep_default_na=False,float_precision='round_trip')
        for r in summary.to_dict('records'):
            cohort=saved if r['cohort']=='observed_at_release' else saved[saved.common_cohort]
            group=cohort[cohort[r['grouping']].eq(r['category'])];assert len(group)==r['patients']
            delta=group.final_top1-group.baseline_top1
            assert abs(100*math.fsum(delta)/len(cohort)-r['temporal_contribution_pp'])<1e-10
            assert int((delta>1e-12).sum())==r['gained'] and int((delta<-1e-12).sum())==r['lost'];group_checks+=1
        for cohort_name in summary.cohort.unique():
            cohort=(saved if cohort_name=='observed_at_release' else saved[saved.common_cohort]).reset_index()
            pubs=sorted(set(cohort.publication));members=[np.flatnonzero(cohort.publication.eq(pub)) for pub in pubs]
            draws=np.random.default_rng(20261111).integers(0,len(pubs),size=(10000,len(pubs)))
            denominator=np.array([len(m) for m in members])[draws].sum(axis=1)
            before=cohort.baseline_top1.to_numpy();after=cohort.final_top1.to_numpy()
            total=np.array([math.fsum(after[m]) for m in members])[draws].sum(axis=1)
            for row in summary[summary.cohort.eq(cohort_name)].to_dict('records'):
                mask=cohort[row['grouping']].eq(row['category']).to_numpy()
                endpoint=np.array([math.fsum(after[m][mask[m]]) for m in members])[draws].sum(axis=1)
                delta=np.array([math.fsum((after-before)[m][mask[m]]) for m in members])[draws].sum(axis=1)
                with np.errstate(invalid='ignore',divide='ignore'):share=100*endpoint/total
                for name,values in [('endpoint',100*endpoint/denominator),('temporal',100*delta/denominator),('share',share)]:
                    expected=np.percentile(values,[2.5,97.5])
                    # CSV leaves an undefined credit-share interval empty when
                    # a resample has zero total credit. Preserve NaN, not zero.
                    given=np.array([float(row[name+suffix]) if row[name+suffix]!='' else np.nan for suffix in ['_ci_low','_ci_high']])
                    np.testing.assert_allclose(given,expected,rtol=0,atol=1e-10,equal_nan=True)
                    finite=np.abs(given-expected);finite=finite[np.isfinite(finite)]
                    if len(finite):worst_interval_difference=max(worst_interval_difference,float(finite.max()))
                    intervals+=1
        if dataset=='hg38_2026-09-03':
            previous=pd.read_csv(P/'lirical/cases.csv',keep_default_na=False).query("audit=='all_causal_gene_diseases'").set_index('patient_id')
            assert saved.category.sort_index().equals(previous.category.sort_index())
            assert (saved.exclusive_source_assertions.sort_index()==previous.exclusive_own_assertions.sort_index()).all()
            endpoint_parity=len(saved)
    result=dict(status='passed',snapshots=len(plan['snapshots']),case_release_rows_checked=checked,
        summary_rows_checked=group_checks,rows_with_own_source=source_cases,baseline_rows_with_own_source=baseline_overlap,
        endpoint_rows_matching_separate_audit=endpoint_parity,code_sha256=hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
        native_component_rows_checked=native_rows,intervals_checked=intervals,interval_max_difference=worst_interval_difference,
        scope='Independent classification, native component/source joins, point accounting and publication-cluster intervals. Full variant-aware ranking is not repeated.')
    from verification_output import write_record
    write_record(P/'all-snapshots/lirical/independent-verification.json',result);print(json.dumps(result,indent=2))


if __name__=='__main__':main()
