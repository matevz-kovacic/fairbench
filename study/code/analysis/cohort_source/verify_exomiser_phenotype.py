"""Separate parser/join implementation for the Exomiser phenotype audit.

No imports from the producing analysis or its reference parser. Checks every
case and witness, point accounting, and publication-cluster intervals.
"""
import csv,hashlib,json,math,re
from collections import defaultdict
from pathlib import Path
import numpy as np
import pandas as pd
P=Path(__file__).resolve().parent


def main():
    support=defaultdict(set)
    source=P/'inputs/exomiser-sources/phenotype-2026-01-08.hpoa'
    with source.open(encoding='utf-8-sig') as stream:
        rows=csv.DictReader((line for line in stream if not line.startswith('#')),delimiter='\t')
        for r in rows:
            if r['aspect']!='P' or r['qualifier']:continue
            # Only complete recognized references establish exclusivity.
            # Unknown/empty pieces retain an explicit non-PMID marker.
            parts=re.split(r'[;,]',r['reference'])
            normalized=set()
            for part in parts:
                part=part.strip()
                m=re.fullmatch(r'(?i)PMID\s*:\s*(\d+)',part)
                if m:normalized.add('PMID:'+str(int(m.group(1))))
                else:normalized.add(part if part else 'UNKNOWN')
            support[(r['database_id'],r['hpo_id'])].update(normalized)
    profiles=defaultdict(set)
    with (P/'all-snapshots/2602-native-human-profiles.tsv').open() as stream:
        for r in csv.DictReader(stream,delimiter='\t'):
            if r['HP_ID'] not in ('','\\N'):profiles[r['GENE_ID']].update((r['DISEASE_ID'],term) for term in r['HP_ID'].split(','))
    pairs=pd.read_csv(P.parent/'corrected-analysis/exomiser/pairs.csv',keep_default_na=False,float_precision='round_trip')
    saved=pd.read_csv(P/'exomiser-phenotype/cases.csv',keep_default_na=False,float_precision='round_trip').set_index('patient_id')
    expected_witnesses=set(); classifications=[]
    for row in pairs.to_dict('records'):
        pid=row['patient_id'];pub=row['publication_cluster'];gene=str(json.loads(row['diagnostics_latest'])['expected_gene']['entrez_id'])
        profile=profiles[gene];exclusive=0;mixed=0
        for disease,hpo in profile:
            refs=support.get((disease,hpo),set())
            if pub in refs:
                own=refs=={pub};exclusive+=own;mixed+=not own
                expected_witnesses.add((pid,disease,hpo,own))
        group=('exclusive_recorded_support_present' if exclusive else 'mixed_recorded_support_only' if mixed else 'no_own_support_traced' if profile else 'no_human_profile')
        actual=saved.loc[pid]
        assert (actual.support_group,int(actual.exclusive_source_pairs),int(actual.mixed_source_pairs))==(group,exclusive,mixed),pid
        assert actual.baseline_top1==row['top1_credit_baseline'] and actual.final_top1==row['top1_credit_latest'],pid
        classifications.append(group)
    w=pd.read_csv(P/'exomiser-phenotype/source-witnesses.csv',keep_default_na=False)
    assert expected_witnesses==set(zip(w.patient_id,w.disease_id,w.hpo_id,w.exclusive))
    pubs=sorted(set(pairs.publication_cluster));members=[np.flatnonzero(pairs.publication_cluster.eq(pub)) for pub in pubs]
    n=np.array([len(m) for m in members]);b=pairs.top1_credit_baseline.to_numpy();f=pairs.top1_credit_latest.to_numpy()
    draws=np.random.default_rng(20261111).integers(0,len(pubs),size=(10000,len(pubs)))
    denom=n[draws].sum(axis=1);totals=np.array([math.fsum(f[m]) for m in members])[draws].sum(axis=1)
    summary=pd.read_csv(P/'exomiser-phenotype/summary.csv',float_precision='round_trip').set_index('category')
    worst=0.0
    for group in sorted(set(classifications)):
        mask=np.array(classifications)==group
        end=np.array([math.fsum(f[m][mask[m]]) for m in members])[draws].sum(axis=1)
        change=np.array([math.fsum((f-b)[m][mask[m]]) for m in members])[draws].sum(axis=1)
        row=summary.loc[group];assert row.patients==int(mask.sum())
        assert row.gained==int(((f-b)[mask]>1e-12).sum()) and row.lost==int(((f-b)[mask]<-1e-12).sum())
        for name,replicates in [('temporal',100*change/denom),('endpoint',100*end/denom),('share',100*end/totals)]:
            actual=[row[name+'_ci_low'],row[name+'_ci_high']];expected=np.percentile(replicates,[2.5,97.5])
            worst=max(worst,float(np.max(np.abs(expected-actual))));np.testing.assert_allclose(actual,expected,rtol=0,atol=1e-10)
    result=dict(status='passed',patients_checked=len(pairs),witnesses_checked=len(w),classification_disagreements=0,
        interval_max_difference=worst,bootstrap_replicates=10000,source_file_sha256=hashlib.sha256(source.read_bytes()).hexdigest(),
        verifier_sha256=hashlib.sha256(Path(__file__).read_bytes()).hexdigest())
    from verification_output import write_record
    write_record(P/'exomiser-phenotype/independent-verification.json',result)
    print(json.dumps(result,indent=2))


if __name__=='__main__':main()
