"""Descriptive accounting for dated source links in native ClinVar records.

A positive link concerns the dated public aggregate associated with the exact
native allele/VariationID. It is not proof of which SCV supplied the native
classification, nor proof that a particular variant changed a patient's rank.
"""
import csv,json
from collections import defaultdict
from pathlib import Path
import pandas as pd
from lirical_cohort import accounting,sha,require
P=Path(__file__).resolve().parent;ROOT=P.parent;BASE=P/'all-snapshots/clinvar'


def main():
    plan=json.loads((P/'all-snapshots/plan.json').read_text())['systems']['exomiser']
    records=pd.read_csv(ROOT/'corrected-analysis/exomiser/records.csv',keep_default_na=False,float_precision='round_trip')
    baseline=pd.read_csv(ROOT/'corrected-analysis/exomiser/pairs.csv',keep_default_na=False,float_precision='round_trip').set_index('patient_id')
    prepared={};summaries=[];completed=[];pending=[]
    for spec in plan['snapshots']:
        component=spec.get('clinvar');source_unresolved=component is None
        native=defaultdict(list);links=defaultdict(list)
        if component:
            folder=BASE/component
            if not (folder/'qualification.json').exists():pending.append(spec['dataset_id']);continue
            if component not in prepared:
                receipt=json.loads((folder/'qualification.json').read_text())
                require(sha(folder/'qualified-links.csv')==receipt['output_sha256'],'Qualified evidence changed')
                with (folder/'lookups.tsv').open() as f:
                    for row in csv.DictReader(f,delimiter='\t'):native[row['patient_id']].append(row)
                with (folder/'qualified-links.csv').open() as f:
                    for row in csv.DictReader(f):links[row['patient_id']].append(row)
                prepared[component]=(native,links,receipt)
            native,links,receipt=prepared[component]
        cases=[]
        for r in records[records.dataset_id.eq(spec['dataset_id'])].to_dict('records'):
            pid=r['patient_id'];b=baseline.loc[pid]
            observed=[x for x in native[pid] if x['found']=='true']
            qualified=[x for x in links[pid] if x['status'] in ('dated_aggregate_support','dated_variant_citation_without_contributing_submission')]
            contributing=[x for x in qualified if x['status']=='dated_aggregate_support']
            category=('standalone_channel_unassessed' if source_unresolved else 'dated_contributing_submission_link' if contributing else
                'dated_variant_citation_contribution_unconfirmed' if qualified else 'current_candidate_without_dated_confirmation' if links[pid] else
                'native_record_no_own_link_discovered' if observed else 'no_standalone_native_record')
            cases.append(dict(patient_id=pid,publication=b.publication_cluster,dataset_id=spec['dataset_id'],
                category=category,standalone_channel_assessed=not source_unresolved,native_records=len(observed) if not source_unresolved else None,
                dated_citation_alleles=len(qualified) if not source_unresolved else None,
                dated_contributing_alleles=len(contributing) if not source_unresolved else None,
                baseline_top1=b.top1_credit_baseline,final_top1=r['top1_credit']))
        frame=pd.DataFrame(cases);dest=BASE/'accounting'/spec['dataset_id'];dest.mkdir(parents=True,exist_ok=True)
        frame.to_csv(dest/'cases.csv',index=False)
        rows,draws=accounting(frame,'category',spec['dataset_id'])
        pd.DataFrame(rows).to_csv(dest/'summary.csv',index=False);summaries.extend(rows)
        record=dict(dataset_id=spec['dataset_id'],patients=len(frame),component=component,source_unresolved=source_unresolved,
                    draws_sha256=draws,outputs={n:sha(dest/n) for n in ['cases.csv','summary.csv']})
        completed.append(record)
    pd.DataFrame(summaries).to_csv(BASE/'summary-all-releases.csv',index=False)
    result=dict(status='completed_available_snapshots',snapshots=len(completed),total=len(plan['snapshots']),
        completed=completed,pending=pending,code_sha256=sha(Path(__file__)),
        scope='Observed credit accounting, not a causal influence estimate. Older combined variant stores and whitelist paths are not audited by standalone ClinVar lookups.')
    (BASE/'accounting-status.json').write_text(json.dumps(result,indent=2)+'\n')
    # Keep the overlap between knowledge channels explicit. Never add their
    # separate contributions: the same patient can occur in both channels.
    final=spec['dataset_id'];variant=BASE/'accounting'/final/'cases.csv'
    phenotype=P/'exomiser-phenotype/cases.csv'
    if variant.exists() and phenotype.exists() and component and final not in pending:
        a=pd.read_csv(variant,keep_default_na=False,float_precision='round_trip')
        b=pd.read_csv(phenotype,keep_default_na=False,float_precision='round_trip')
        combined=a.merge(b[['patient_id','support_group']],on='patient_id',validate='one_to_one')
        ph=combined.support_group.isin(['exclusive_recorded_support_present','mixed_recorded_support_only'])
        va=combined.dated_citation_alleles.gt(0)
        combined['channel_group']=['both_recorded_links' if x and y else 'phenotype_recorded_link_only' if x else
            'dated_variant_link_only' if y else 'neither_link_traced' for x,y in zip(ph,va)]
        rows,draws=accounting(combined,'channel_group','exomiser_endpoint_channels')
        combined.to_csv(BASE/'endpoint-channel-cases.csv',index=False)
        pd.DataFrame(rows).to_csv(BASE/'endpoint-channel-summary.csv',index=False)
    print('ClinVar accounting snapshots:',len(completed),'/',len(plan['snapshots']))


if __name__=='__main__':main()
