"""Check the joint phenotype/variant partition without double-counting patients."""
import math
from pathlib import Path
import numpy as np
import pandas as pd
P=Path(__file__).resolve().parent;BASE=P/'all-snapshots/clinvar'


def verify(classifications):
    path=BASE/'endpoint-channel-cases.csv'
    if not path.exists():return dict(status='not_yet_generated')
    cases=pd.read_csv(path,keep_default_na=False,float_precision='round_trip')
    phenotype=pd.read_csv(P/'exomiser-phenotype/cases.csv',keep_default_na=False,float_precision='round_trip').set_index('patient_id')
    pairs=pd.read_csv(P.parent/'corrected-analysis/exomiser/pairs.csv',keep_default_na=False,float_precision='round_trip').set_index('patient_id')
    assert not cases.patient_id.duplicated().any() and set(cases.patient_id)==set(pairs.index)
    links,_=classifications['2602_hg38']
    for row in cases.itertuples():
        pid=row.patient_id
        ph=phenotype.loc[pid].support_group in ('exclusive_recorded_support_present','mixed_recorded_support_only')
        va=any(r['status'] in ('dated_aggregate_support','dated_variant_citation_without_contributing_submission') for r in links[pid])
        expected=('both_recorded_links' if ph and va else 'phenotype_recorded_link_only' if ph else
                  'dated_variant_link_only' if va else 'neither_link_traced')
        assert row.channel_group==expected
        assert row.baseline_top1==pairs.loc[pid].top1_credit_baseline
        assert row.final_top1==pairs.loc[pid].top1_credit_latest
    pubs=sorted(set(cases.publication));members=[np.flatnonzero(cases.publication.eq(pub)) for pub in pubs]
    draws=np.random.default_rng(20261111).integers(0,len(pubs),size=(10000,len(pubs)))
    denominator=np.array([len(m) for m in members])[draws].sum(axis=1)
    b=cases.baseline_top1.to_numpy();f=cases.final_top1.to_numpy()
    totals=np.array([math.fsum(f[m]) for m in members])[draws].sum(axis=1)
    summary=pd.read_csv(BASE/'endpoint-channel-summary.csv',float_precision='round_trip').set_index('category')
    checked=0
    for name in sorted(set(cases.channel_group)):
        mask=cases.channel_group.eq(name).to_numpy();row=summary.loc[name]
        assert row.patients==int(mask.sum())
        end=np.array([math.fsum(f[m][mask[m]]) for m in members])[draws].sum(axis=1)
        delta=np.array([math.fsum((f-b)[m][mask[m]]) for m in members])[draws].sum(axis=1)
        with np.errstate(invalid='ignore',divide='ignore'):shares=100*end/totals
        for field,values in [('endpoint',100*end/denominator),('temporal',100*delta/denominator),('share',shares)]:
            np.testing.assert_allclose([row[field+'_ci_low'],row[field+'_ci_high']],np.percentile(values,[2.5,97.5]),rtol=0,atol=1e-10,equal_nan=True)
            checked+=1
    return dict(status='passed',patients=len(cases),groups=len(summary),intervals_checked=checked,disagreements=0)
