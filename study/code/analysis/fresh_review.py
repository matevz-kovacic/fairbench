"""Review-informed descriptive analyses of new runs; no resource intervention.

Source groups are defined once at each system's actual final resource state.
Unresolved provenance is not independent evidence. Candidate retention and a
native component witness are reported separately, never converted to a causal
fraction of accuracy. This plan follows earlier exploratory results.
"""
import argparse
import json
from pathlib import Path
import sys
import tempfile
import pandas as pd
import fresh_analysis as main
from proof_stats import accounting


def groups(cases, system):
    if system != 'exomiser': return cases.category.replace({'none_exclusive':'none_exclusive_recorded','gene_absent':'unannotated'})
    result=[]
    for row in cases.itertuples():
        result.append('source_unresolved' if row.support_group == 'source_version_unresolved' else
                      'unannotated' if row.native_profile_pairs == 0 else
                      'all_exclusive' if row.exclusive_source_pairs == row.native_profile_pairs else
                      'some_exclusive' if row.exclusive_source_pairs else 'none_exclusive_recorded')
    return pd.Series(result,index=cases.index)


def fixed_groups(pairs, frame, cases, system):
    final=cases.set_index('patient_id')
    main.require(final.index.is_unique and set(final.index)==set(pairs.patient_id),'Source/cohort mismatch')
    # Retain one set of patients across the available post-January states.
    # This is NOT a claim that systems have identical native package dates.
    later=frame[frame.dataset_date.ge('2026-01-08')]
    sets=[set(f.patient_id) for _,f in later.groupby('dataset_id')]
    common=set.intersection(*sets) if sets else set()
    summaries=[]
    for state,records in later.groupby('dataset_id',sort=True):
        selected=records[records.patient_id.isin(common)].set_index('patient_id')
        if selected.empty: continue
        held=final.loc[sorted(common)].copy()
        held['final_top1']=selected.loc[held.index,'top1_credit']
        values,draws=accounting(held.reset_index(),'endpoint_group',system+':'+state)
        summaries.extend(dict(**r,system=system,dataset_id=state,cohort_n=len(common),
            source_group_reference='actual_final_resource_state',draws_sha256=draws) for r in values)
    return summaries


def full_output_keys(diag,system):
    main.require('native_causal_gene_records' in diag,'Native gene evidence was not retained')
    records=diag['native_causal_gene_records']
    if not records:return set(),'causal_gene_not_returned'
    keys=set(); emitted=False
    for gene in records:
        if system=='exomiser':
            priority=gene.get('priorityResults',{}).get('HIPHIVE_PRIORITY',{})
            emitted |= 'phenotypeEvidence' in priority
            for evidence in priority.get('phenotypeEvidence',[]):
                model=evidence['model']
                if model['organism']!='HUMAN':continue
                did=model['disease']['diseaseId']
                for term in evidence['bestPhenotypeMatches']:
                    keys.add((did,term['query']['id'],term['match']['id'],'observed'))
        else:
            for sign,name in (('observed','observedPhenotypicFeatures'),('excluded','excludedPhenotypicFeatures')):
                emitted |= name in gene
                for term in gene.get(name,[]):keys.add((gene['diseaseId'],term['query'],term['match'],sign))
    return keys, 'native_phenotype_trace_present' if emitted else 'phenotype_trace_not_emitted'


def scoring_counts(cases, frame, witness, system):
    records=frame.set_index('patient_id'); rows=[]
    for row in cases.itertuples():
        diag=json.loads(records.loc[row.patient_id,'diagnostics'])
        keys,status=full_output_keys(diag,system)
        main.require(bool(diag['native_causal_gene_records']) == (records.loc[row.patient_id,'outcome']=='ranked'),
                     'Retained native gene record disagrees with ranked outcome')
        hits=witness[witness.patient_id.eq(row.patient_id)]
        hitkeys={(r.disease_id,r.query,r.match,'observed') for r in hits.itertuples()} if system=='exomiser' else {
            (r.disease_id,r.query_hpo_id,r.matching_hpo_id,r.query_sign) for r in hits.itertuples()}
        rows.append(dict(system=system,patient_id=row.patient_id,endpoint_group=row.endpoint_group,
            source_link_present=row.endpoint_group in ('all_exclusive','some_exclusive'),
            native_component_witness=bool(hitkeys),causal_gene_returned=bool(diag['native_causal_gene_records']),
            full_output_witness=bool(hitkeys & keys),full_output_status=status))
    return rows


def variants(frame, directory, system):
    rows=[];verified={}
    for row in frame.itertuples():
        diag=json.loads(row.diagnostics);audit=diag.get('variant_resource_audit')
        main.require(audit is not None,'Variant store audit missing')
        fingerprint=audit['audit_fingerprint']
        main.require(len(fingerprint)==64 and all(c in '0123456789abcdef' for c in fingerprint),'Unsafe audit identifier')
        key=(row.dataset_id,fingerprint)
        if key not in verified:
            folder=directory/'variant-audits'/row.dataset_id/fingerprint
            receipt=main.read_json(folder/'manifest.json')
            main.require(receipt['status']=='passed' and main.sha(folder/'records.tsv')==receipt['output_sha256']==audit['record_sha256'],
                         'Variant audit bytes differ')
            main.require(receipt['identity']['stores']==audit['stores'],'Variant store identity differs')
            verified[key]=receipt['output_sha256']
        for v in audit['normalized_causal_variants']:
            rows.append(dict(system=system,patient_id=row.patient_id,dataset_id=row.dataset_id,
                dataset_date=row.dataset_date,baseline=row.dataset_index==0,
                outcome=row.outcome,top1_credit=row.top1_credit,**v,
                consumed_store_sha256=audit['stores'][v['store']]['sha256']))
    return rows


def run(root,output):
    root,output=Path(root),Path(output);output.mkdir(parents=True,exist_ok=True)
    all_groups=[];trajectories=[];sensitivities=[];scoring=[];variant_rows=[];inputs={}
    for system in main.SYSTEMS:
        paths=list((root/'results/native/main'/system).glob('*/results.sqlite'))
        main.require(len(paths)==1,'Ambiguous fresh native run')
        directory=paths[0].parent
        pairs,frame,_,_,_,hashes=main.read_native(directory,system)
        inputs[system]=hashes
        if system in ('exomiser','lirical'):
            folder=root/'results/source-components'/system
            report=main.read_json(folder/'verification.json');main.require(report['status']=='passed','Unverified components')
            inputs[system+'_source_report']=main.sha(folder/'verification.json')
            table=[]
            for state in report['snapshots']:
                path=folder/state['dataset_id']/'cases.csv'
                main.require(main.sha(path)==state['outputs']['cases.csv'],'Changed source groups')
                table.append(pd.read_csv(path,keep_default_na=False,float_precision='round_trip'))
            states=pd.concat(table,ignore_index=True)
            endpoint=pairs.dataset_id_latest.unique();main.require(len(endpoint)==1,'Ambiguous endpoint')
            cases=states[states.dataset_id.eq(endpoint[0])].copy()
            presence='native_profile_pairs' if system=='exomiser' else 'source_assertions'
            index=states.set_index(['patient_id','dataset_id'])
            baseline={r.patient_id:int(index.loc[(r.patient_id,r.dataset_id_baseline),presence])>0 for r in pairs.itertuples()}
            cases['endpoint_group']=groups(cases,system)
            witness=pd.read_csv(folder/endpoint[0]/'native-source-witnesses.csv',keep_default_na=False,float_precision='round_trip')
            if 'exclusive' in witness:witness=witness[witness.exclusive.eq(True)]
            scoring.extend(scoring_counts(cases,frame[frame.dataset_id.eq(endpoint[0])],witness,system))
            variant_rows.extend(variants(frame,directory,system))
        else:
            folder=root/'results/source-proof/profiles';path=folder/f'cases-{system}.csv'
            report=main.read_json(folder/'verification.json')
            inputs[system+'_source_report']=main.sha(folder/'verification.json')
            main.require(report['status']=='passed' and main.sha(path)==report['outputs'][path.name],'Changed profile source groups')
            cases=pd.read_csv(path,keep_default_na=False,float_precision='round_trip').rename(columns={
                'publication_cluster':'publication','top1_credit_baseline':'baseline_top1','top1_credit_latest':'final_top1'})
            cases['endpoint_group']=groups(cases,system)
            expected={'phrank':'snapshot_annotated_genes','phen2disease':'snapshot_disease_associated_genes'}[system]
            prior=frame[frame.dataset_index.eq(0)]
            main.require(all(json.loads(r.diagnostics)['candidate_policy']==expected for r in prior.itertuples()),'Unverified baseline candidate policy')
            baseline=dict(zip(prior.patient_id,prior.outcome.eq('ranked')))
        values,draws=accounting(cases,'endpoint_group',system)
        all_groups.extend(dict(**r,system=system,whole_cohort_n=len(cases),draws_sha256=draws) for r in values)
        trajectories.extend(fixed_groups(pairs,frame,cases,system))
        selected=cases[cases.endpoint_group.eq('none_exclusive_recorded') & cases.patient_id.map(baseline)]
        subset=pairs[pairs.patient_id.isin(selected.patient_id)]
        if subset.publication_cluster.nunique()>1:
            sensitivities.extend(main.summarize(subset,system,'baseline_annotated_no_exclusive_endpoint_link'))
        else:
            sensitivities.append(dict(system=system,scope='baseline_annotated_no_exclusive_endpoint_link',
                n=len(subset),status='insufficient_publication_clusters'))
    for name,rows in [('endpoint-groups',all_groups),('fixed-source-group-trajectories',trajectories),
                      ('baseline-annotated-sensitivity',sensitivities),('native-scoring-route-patients',scoring),
                      ('causal-variant-store-records',variant_rows)]:main.save_csv(output/(name+'.csv'),rows)
    counts=[]
    for system in ('exomiser','lirical'):
        rows=[r for r in scoring if r['system']==system]
        counts.append(dict(system=system,patients=len(rows),**{k:sum(bool(r[k]) for r in rows) for k in (
            'source_link_present','native_component_witness','causal_gene_returned','full_output_witness')},
            phenotype_trace_not_emitted=sum(r['full_output_status']=='phenotype_trace_not_emitted' for r in rows)))
    main.save_csv(output/'native-scoring-route-counts.csv',counts)
    report=dict(status='passed',inputs=inputs,outputs={p.name:main.sha(p) for p in sorted(output.glob('*.csv'))},
        code_sha256=main.sha(Path(__file__)),resource_removal_performed=False,
        interpretation='Endpoint-defined descriptive groups; native route counts are not counterfactual rank effects. Store presence is not patient-publication provenance.')
    main.save_json(output/'verification.json',report);return report


def verify(root,output):
    expected=main.read_json(Path(output)/'verification.json')
    main.require({p.name:main.sha(p) for p in Path(output).glob('*.csv')}==expected['outputs'],'Review outputs changed')
    with tempfile.TemporaryDirectory() as tmp:actual=run(root,Path(tmp))
    main.require(actual==expected,'Review calculations differ on regeneration')
    return dict(status='passed',recalculated_files=len(expected['outputs']))


if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--root',type=Path,default=Path('/repository'))
    p.add_argument('--output',type=Path,default=Path('/output/review'))
    p.add_argument('--verify',action='store_true');args=p.parse_args()
    print(json.dumps((verify if args.verify else run)(args.root,args.output)))
