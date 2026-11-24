"""Recompute every available snapshot's classifications without producer imports."""
import csv,hashlib,json,math,re
from collections import defaultdict
from pathlib import Path
import numpy as np
import pandas as pd

P=Path(__file__).resolve().parent


def digest(path):
    with path.open('rb') as f:return hashlib.file_digest(f,'sha256').hexdigest()


def source_rows(path):
    with path.open(encoding='utf-8-sig') as f:
        for line in f:
            first=line.split('\t')[0].lstrip('#')
            if first not in ('database_id','DatabaseID'):continue
            header=line.rstrip('\r\n').split('\t');break
        else:raise ValueError('No annotation header')
        names={'#DatabaseID':'database_id','DatabaseID':'database_id','#database_id':'database_id',
               'HPO_ID':'hpo_id','Reference':'reference','Qualifier':'qualifier','Aspect':'aspect'}
        header=[names.get(x,x) for x in header]
        for fields in csv.reader((line for line in f if not line.startswith('#')),delimiter='\t'):
            if not fields:continue
            assert len(fields)==len(header)
            yield dict(zip(header,fields))


def main():
    plan=json.loads((P/'all-snapshots/plan.json').read_text())['systems']['exomiser']
    records=pd.read_csv(P.parent/'corrected-analysis/exomiser/records.csv',keep_default_na=False,float_precision='round_trip')
    baselines=pd.read_csv(P.parent/'corrected-analysis/exomiser/pairs.csv',keep_default_na=False,float_precision='round_trip').set_index('patient_id')
    versions={r['component']:r for r in json.loads((P/'all-snapshots/exomiser-sources/source-versions.json').read_text())['resources']}
    fixed=set.intersection(*[set(g.patient_id) for _,g in records.groupby('dataset_id')])
    assets={};checked=[];intervals=0;max_error=0.;total=0;baseline_own=0;traceable_baseline=0
    for spec in plan['snapshots']:
        directory=P/'all-snapshots/exomiser-analysis'/spec['dataset_id']
        if not (directory/'verification.json').exists():continue
        key=spec['phenotype'];native=P/'all-snapshots/exomiser'/key
        receipt=json.loads((native/'verification.json').read_text())
        assert digest(native/'native-human-profiles.tsv')==receipt['outputs']['native-human-profiles.tsv']
        if key not in assets:
            models=defaultdict(set)
            with (native/'native-human-profiles.tsv').open() as f:
                for r in csv.DictReader(f,delimiter='\t'):
                    if r['HP_ID']:models[r['GENE_ID']].update((r['DISEASE_ID'],h) for h in r['HP_ID'].split(','))
            provenance=defaultdict(set);version=versions[key]
            traced=version['status']=='declared_source_acquired'
            if traced:
                path=P/'all-snapshots/exomiser-sources'/version['file'];assert digest(path)==version['sha256']
                for r in source_rows(path):
                    if r['qualifier'] or r['aspect']!='P':continue
                    normalized=set()
                    for token in re.split('[;,]',r['reference']):
                        token=token.strip();m=re.fullmatch(r'(?i)PMID\s*:\s*(\d+)',token)
                        normalized.add('PMID:'+str(int(m[1])) if m else token or 'UNKNOWN')
                    provenance[r['database_id'],r['hpo_id']].update(normalized)
            assets[key]=(models,provenance,traced)
        models,provenance,traced=assets[key]
        actual=pd.read_csv(directory/'cases.csv',keep_default_na=False,float_precision='round_trip').set_index('patient_id')
        original=records[records.dataset_id.eq(spec['dataset_id'])]
        assert set(actual.index)==set(original.patient_id)
        for r in original.to_dict('records'):
            pid=r['patient_id'];b=baselines.loc[pid];a=actual.loc[pid]
            gene=str(json.loads(r['diagnostics'])['expected_gene']['entrez_id']);profile=models[gene]
            exclusive=sum(provenance.get(t)=={b.publication_cluster} for t in profile) if traced else ''
            mixed=sum(b.publication_cluster in provenance.get(t,set()) and provenance[t]!={b.publication_cluster} for t in profile) if traced else ''
            group=('no_human_profile' if not profile else 'annotation_source_unresolved' if not traced else
                   'exclusive_recorded_support_present' if exclusive else 'mixed_recorded_support_only' if mixed else 'no_own_support_traced')
            assert a.category==group and a.native_profile_pairs==len(profile),(pid,spec['dataset_id'])
            assert (a.exclusive_source_pairs,a.mixed_source_pairs)==(exclusive,mixed)
            assert a.baseline_top1==b.top1_credit_baseline and a.final_top1==r['top1_credit']
            assert a.common_cohort==(pid in fixed)
            if traced and spec['dataset_id']==b.dataset_id_baseline:
                traceable_baseline+=1;baseline_own+=bool(exclusive or mixed)
            total+=1
        summary=pd.read_csv(directory/'summary.csv',float_precision='round_trip')
        for cohort,frame in [('observed_at_release',actual.reset_index()),('observed_at_every_release',actual.reset_index().query('common_cohort'))]:
            pubs=sorted(set(frame.publication));members=[np.flatnonzero(frame.publication.eq(p)) for p in pubs]
            b=frame.baseline_top1.to_numpy();f=frame.final_top1.to_numpy()
            draws=np.random.default_rng(20261111).integers(0,len(pubs),size=(10000,len(pubs)))
            denominators=np.array([len(m) for m in members])[draws].sum(axis=1)
            totals=np.array([math.fsum(f[m]) for m in members])[draws].sum(axis=1)
            for group in sorted(set(frame.category)):
                mask=frame.category.eq(group).to_numpy();row=summary[(summary.cohort==cohort)&(summary.category==group)].iloc[0]
                assert row.patients==int(mask.sum())
                assert row.gained==int(((f-b)[mask]>1e-12).sum()) and row.lost==int(((f-b)[mask]<-1e-12).sum())
                end=np.array([math.fsum(f[m][mask[m]]) for m in members])[draws].sum(axis=1)
                delta=np.array([math.fsum((f-b)[m][mask[m]]) for m in members])[draws].sum(axis=1)
                with np.errstate(invalid='ignore',divide='ignore'):shares=100*end/totals
                for name,values in [('endpoint',100*end/denominators),('temporal',100*delta/denominators),('share',shares)]:
                    expected=np.percentile(values,[2.5,97.5]);saved=np.array([row[name+'_ci_low'],row[name+'_ci_high']])
                    np.testing.assert_allclose(saved,expected,rtol=0,atol=1e-10,equal_nan=True)
                    differences=np.abs(saved-expected);finite=differences[np.isfinite(differences)]
                    if len(finite):max_error=max(max_error,float(finite.max()))
                    intervals+=1
        checked.append(spec['dataset_id']);print('Verified',spec['dataset_id'],len(actual),flush=True)
    result=dict(status='passed_available_snapshots',snapshots_checked=len(checked),total_snapshots=len(plan['snapshots']),
        snapshot_ids=checked,case_snapshot_rows=total,intervals_checked=intervals,interval_max_difference=max_error,
        traceable_baseline_cells=traceable_baseline,traceable_baseline_cells_with_own_support=baseline_own,
        classification_disagreements=0,verifier_sha256=digest(Path(__file__)),
        limitation='Unresolved annotation source versions are explicitly untraceable, not negative evidence.')
    from verification_output import write_record
    write_record(P/'all-snapshots/exomiser-analysis/independent-verification.json',result)
    print(json.dumps(result,indent=2))


if __name__=='__main__':main()
