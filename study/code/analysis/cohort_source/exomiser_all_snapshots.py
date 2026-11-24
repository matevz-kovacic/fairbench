"""Account for source overlap in native human models at every saved snapshot.

Unidentified annotation versions remain an explicit untraceable group. They
must not be treated as absence of own-publication evidence. Native model
digests bind legacy exports to the completed conversion-preservation checks.
"""
import csv,json
from collections import defaultdict
from pathlib import Path
import pandas as pd
from lirical_cohort import reference_set,sha,require,accounting
from hpo_source_reader import rows as hpo_rows
P=Path(__file__).resolve().parent;ROOT=P.parent
BASE=P/'all-snapshots/exomiser';OUT=P/'all-snapshots/exomiser-analysis';OUT.mkdir(exist_ok=True)


def main():
    plan=json.loads((P/'all-snapshots/plan.json').read_text())['systems']['exomiser']
    versions={r['component']:r for r in json.loads((P/'all-snapshots/exomiser-sources/source-versions.json').read_text())['resources']}
    records=pd.read_csv(ROOT/'corrected-analysis/exomiser/records.csv',keep_default_na=False,float_precision='round_trip')
    baseline=pd.read_csv(ROOT/'corrected-analysis/exomiser/pairs.csv',keep_default_na=False,float_precision='round_trip').set_index('patient_id')
    groups={d:g for d,g in records.groupby('dataset_id')};common=set.intersection(*[set(g.patient_id) for g in groups.values()])
    prepared={};summaries=[];completed=[];pending=[]
    for spec in plan['snapshots']:
        key=spec['phenotype'];folder=BASE/key;receipt_path=folder/'verification.json'
        if not receipt_path.exists():pending.append(spec['dataset_id']);continue
        receipt=json.loads(receipt_path.read_text());require(receipt['status']=='verified','Native export failed')
        require(sha(folder/'native-human-profiles.tsv')==receipt['outputs']['native-human-profiles.tsv'],'Native model export changed')
        if key not in prepared:
            profiles=defaultdict(set)
            with (folder/'native-human-profiles.tsv').open(encoding='utf-8') as stream:
                for row in csv.DictReader(stream,delimiter='\t'):
                    if row['HP_ID']:profiles[row['GENE_ID']].update((row['DISEASE_ID'],t) for t in row['HP_ID'].split(','))
            version=versions[key];support=defaultdict(set)
            traceable=version['status']=='declared_source_acquired'
            if traceable:
                source=P/'all-snapshots/exomiser-sources'/version['file'];require(sha(source)==version['sha256'],'Declared HPO input changed')
                with source.open(encoding='utf-8-sig') as stream:
                    for row in hpo_rows(stream):
                        if row['qualifier'] or row['aspect']!='P':continue
                        support[row['database_id'],row['hpo_id']].update(reference_set(row['reference']))
            prepared[key]=(profiles,support,traceable)
        profiles,support,traceable=prepared[key]
        cases=[]
        for r in groups[spec['dataset_id']].to_dict('records'):
            pid=r['patient_id'];b=baseline.loc[pid];gene=str(json.loads(r['diagnostics'])['expected_gene']['entrez_id'])
            require(r['outcome'] in ['ranked','not_ranked'],'Failed outcomes cannot be zero')
            profile=profiles[gene];exclusive=sum(support.get(x)=={b.publication_cluster} for x in profile) if traceable else None
            mixed=sum(b.publication_cluster in support.get(x,set()) and support[x]!={b.publication_cluster} for x in profile) if traceable else None
            category=('no_human_profile' if not profile else 'annotation_source_unresolved' if not traceable else
                'exclusive_recorded_support_present' if exclusive else 'mixed_recorded_support_only' if mixed else 'no_own_support_traced')
            cases.append(dict(patient_id=pid,publication=b.publication_cluster,gene_id=gene,dataset_id=spec['dataset_id'],
                category=category,source_version_traceable=traceable,native_profile_pairs=len(profile),
                exclusive_source_pairs=exclusive,mixed_source_pairs=mixed,
                baseline_top1=b.top1_credit_baseline,final_top1=r['top1_credit'],
                baseline_cell=(spec['dataset_id']==b.dataset_id_baseline),
                before_publication=(r['dataset_date']<r['patient_publication_date']),common_cohort=(pid in common)))
        cases=pd.DataFrame(cases);dest=OUT/spec['dataset_id'];dest.mkdir(exist_ok=True);cases.to_csv(dest/'cases.csv',index=False)
        rows=[]
        for cohort,frame in [('observed_at_release',cases),('observed_at_every_release',cases[cases.common_cohort])]:
            part,draws=accounting(frame,'category',spec['dataset_id'])
            for row in part:row.update(cohort=cohort,cohort_n=len(frame),source_version_traceable=traceable,draws_sha256=draws)
            rows.extend(part)
        pd.DataFrame(rows).to_csv(dest/'summary.csv',index=False);summaries.extend(rows)
        record=dict(status='completed',dataset_id=spec['dataset_id'],patients=len(cases),
            source_version_traceable=traceable,source_version=versions[key],native_export_receipt_sha256=sha(receipt_path),
            baseline_cells=len(cases[cases.baseline_cell]),
            traceable_baseline_cells=int((cases.baseline_cell & cases.source_version_traceable).sum()),
            traceable_baseline_cells_with_own_support=int((cases.baseline_cell & cases.source_version_traceable &
                (pd.to_numeric(cases.exclusive_source_pairs,errors='coerce').fillna(0)+
                 pd.to_numeric(cases.mixed_source_pairs,errors='coerce').fillna(0)).gt(0)).sum()),
            output_hashes={n:sha(dest/n) for n in ['cases.csv','summary.csv']},code_sha256=sha(Path(__file__)))
        (dest/'verification.json').write_text(json.dumps(record,indent=2)+'\n');completed.append(record)
    if summaries:pd.DataFrame(summaries).to_csv(OUT/'summary-all-releases.csv',index=False)
    status=dict(completed=len(completed),total=len(plan['snapshots']),snapshots=completed,pending=pending,
        scope='All observed snapshots; untraceable annotation versions remain explicit, never zero overlap. Accounting is not a causal effect estimate.')
    (OUT/'status.json').write_text(json.dumps(status,indent=2)+'\n')
    print('Exomiser snapshots analyzed',len(completed),'/',len(plan['snapshots']))


if __name__=='__main__':main()
