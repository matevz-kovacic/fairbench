"""Independent table-join check of the LIRICAL cohort classifications."""
import gzip
import hashlib
import io
import json
from pathlib import Path
import re
import pandas as pd
import numpy as np

HERE=Path(__file__).resolve().parent
ROOT=HERE.parent


def refs(value):
    found=set()
    for item in re.split('[;|]',value):
        item=item.strip()
        if not item:continue
        if re.fullmatch('PMID:[1-9][0-9]*',item,re.I):found.add(item.upper())
        else:
            item=re.sub(r'^https?://(?:dx\.)?doi\.org/','DOI:',item,flags=re.I)
            if re.fullmatch(r'DOI:10\.[0-9]{4,9}/\S+',item,re.I):found.add('DOI:'+item[4:].lower())
            else:found.add('UNKNOWN')
    return frozenset(found or ['UNKNOWN'])


def main():
    path=next((ROOT/'lirical-pilot-r1/traces/lirical/snapshots').glob('*/snapshot.json'))
    s=json.loads(path.read_text())
    def text(key):
        raw=gzip.decompress((path.parent/s['files'][key]['stored_path']).read_bytes())
        if hashlib.sha256(raw).hexdigest()!=s['files'][key]['raw_sha256']:raise ValueError('Source changed')
        return raw.decode('utf-8-sig')
    hpo=pd.read_csv(io.StringIO('\n'.join(l for l in text('phenotype.hpoa').splitlines() if not l.startswith('#'))),
        sep='\t',dtype=str,keep_default_na=False)
    hpo=hpo[(hpo.qualifier=='')&(hpo.aspect=='P')].copy()
    lookup={v:refs(v) for v in hpo.reference.unique()};hpo['support']=hpo.reference.map(lookup)
    grouped=hpo.groupby(['database_id','hpo_id']).support.agg(lambda v:frozenset().union(*v)).reset_index()
    mapping=pd.read_csv(io.StringIO(text('mim2gene_medgen')),sep='\t',dtype=str,keep_default_na=False)
    mapping=mapping[mapping.type.eq('phenotype')].copy();mapping['database_id']='OMIM:'+mapping['#MIM number']
    joined=mapping[['GeneID','database_id']].drop_duplicates().merge(grouped,on='database_id',how='inner')
    genes={g:x for g,x in joined.groupby('GeneID')};mapped=set(mapping.GeneID)
    cases=pd.read_csv(HERE/'lirical/cases.csv',dtype={'gene_id':str},keep_default_na=False,float_precision='round_trip')
    comparisons=0
    for row in cases.to_dict('records'):
        data=genes.get(row['gene_id'],joined.iloc[:0])
        mapped_diseases=set(mapping.loc[mapping.GeneID.eq(row['gene_id']),'database_id'])
        if row['audit']=='reported_diseases_mapped_to_causal_gene':
            reported=set(row['reported_disease_ids'].split(';'));data=data[data.database_id.isin(reported)];mapped_diseases &= reported
        own=sum(v==frozenset([row['publication']]) for v in data.support)
        any_own=sum(row['publication'] in v for v in data.support)
        category=('no_mapped_disease' if not mapped_diseases else 'no_phenotype_assertions' if data.empty
                  else 'all_exclusive' if own==len(data) else 'some_exclusive' if own else 'none_exclusive_recorded')
        expected=(len(data),own,any_own,category)
        got=(row['assertion_count'],row['exclusive_own_assertions'],row['any_own_support_assertions'],row['category'])
        if expected!=got:raise ValueError('Independent join mismatch: '+row['patient_id'])
        comparisons+=1
    summary=pd.read_csv(HERE/'lirical/summary.csv')
    for (audit,column),block in summary.groupby(['audit','grouping']):
        cohort=cases[cases.audit.eq(audit)]
        if block.patients.sum()!=len(cohort):raise ValueError('Accounting omitted cases')
        np.testing.assert_allclose(block.temporal_contribution_pp.sum(),100*(cohort.final_top1-cohort.baseline_top1).mean(),rtol=0,atol=1e-10)
        for row in block.to_dict('records'):
            data=cohort[cohort[column].eq(row['category'])]
            np.testing.assert_allclose(row['temporal_contribution_pp'],100*(data.final_top1-data.baseline_top1).sum()/len(cohort),rtol=0,atol=1e-10)
            if row['gained']+row['lost']+row['unchanged']!=len(data):raise ValueError('Movement counts differ')
    result=dict(status='passed',independently_reclassified_case_scope_rows=comparisons,
        disagreements=0,summary_rows_checked=len(summary),
        method='Independent pandas mapping/assertion join and separately implemented conservative reference parser',
        interval_scope='Point accounting checked independently; bootstrap intervals use the declared primary implementation')
    from verification_output import write_record
    write_record(HERE/'lirical/independent-verification.json',result)
    print(json.dumps(result,indent=2))


if __name__=='__main__':main()
