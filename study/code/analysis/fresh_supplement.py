"""Generate supporting analyses from fresh, verified primary measurements.

This module defines cohorts from their stated rules, not saved patient lists.
Background donors are linked by the VCF hash consumed by the native run.
Unknown provenance is an error or an explicit unknown, never a negative result.
"""
from collections import defaultdict, Counter
import argparse
import hashlib
import json
from pathlib import Path
import tempfile

import numpy as np
import pandas as pd
import fresh_analysis as main


def longitudinal(pairs, frame, system, *, draws=main.DRAWS):
    baseline=frame[frame.dataset_index.eq(0)].set_index('patient_id')
    first_later=frame.loc[frame.dataset_index.gt(0),'dataset_date'].min()
    fixed=set(frame.loc[frame.dataset_date.eq(first_later)&frame.dataset_index.gt(0),'patient_id'])
    main.require(fixed and baseline.loc[sorted(fixed)].dataset_date.nunique()==1,'Ambiguous illustrative cohort')
    fixed_pairs=pairs[pairs.patient_id.isin(fixed)]
    pubs=fixed_pairs.groupby('publication_cluster').size().sort_values(ascending=False)
    genes=fixed_pairs.groupby('gene_symbol').size().sort_values(ascending=False)
    concentration=dict(system=system,cases=len(fixed),publications=len(pubs),first_later=first_later,
        largest_publication=pubs.index[0],largest_publication_cases=int(pubs.iloc[0]),
        top3_publications_cases=int(pubs.head(3).sum()),largest_gene=genes.index[0],largest_gene_cases=int(genes.iloc[0]),
        NF1_cases=int(fixed_pairs.gene_symbol.eq('NF1').sum()),ANKRD11_cases=int(fixed_pairs.gene_symbol.eq('ANKRD11').sum()))
    rows, trajectories, endpoints, adjacent = [], [], [], []
    january=set(frame.loc[frame.dataset_date.eq('2026-01-08') & frame.dataset_index.gt(0),'patient_id'])
    dates=sorted(frame.dataset_date.unique())
    for index,day in enumerate(dates):
        current=frame[frame.dataset_date.eq(day)]
        for subset,selected in (('all_later_pairs',current[current.dataset_index.gt(0)]),
                                ('fixed_illustrative',current[current.patient_id.isin(fixed)])):
            if selected.empty:continue
            if subset=='fixed_illustrative':main.require(set(selected.patient_id)==fixed,'Changing illustrative membership')
            prior=baseline.loc[selected.patient_id]
            for k in main.KS:
                before=prior[f'top{k}_credit'].to_numpy(); after=selected[f'top{k}_credit'].to_numpy()
                row=dict(system=system,subset=subset,dataset_date=day,top_k=k,n=len(selected),
                    baseline_percent=100*before.mean(),later_percent=100*after.mean(),difference_pp=100*(after-before).mean())
                (rows if subset=='all_later_pairs' else trajectories).append(row)
        if january and day in ('2026-01-08','2026-02-16',dates[-1]):
            selected=current[current.patient_id.isin(january)].set_index('patient_id')
            main.require(set(selected.index)==january,'Fixed January endpoint missing observations')
            pair=pairs[pairs.patient_id.isin(january)].copy()
            for k in main.KS:pair[f'top{k}_credit_latest']=pair.patient_id.map(selected[f'top{k}_credit'])
            if pair.publication_cluster.nunique()>1:
                endpoints.extend(dict(**r,endpoint=day) for r in main.summarize(pair,system,'fixed_january_later_cases',draws=draws))
        if index:
            previous=frame[frame.dataset_date.eq(dates[index-1])]
            joined=previous.merge(current,on='patient_id',suffixes=('_before','_after'),validate='one_to_one')
            delta=joined.top1_credit_after-joined.top1_credit_before
            adjacent.append(dict(system=system,previous=dates[index-1],endpoint=day,cases=len(joined),
                gained=int((delta>1e-12).sum()),lost=int((delta < -1e-12).sum()),
                contribution_pp=100*delta.sum()/len(pairs),net_credit_change=float(delta.sum()),
                candidate_entries=int((joined.outcome_before.eq('not_ranked')&joined.outcome_after.eq('ranked')).sum())))
    return {'all-snapshot-pairs':rows,'fixed-trajectories':trajectories,'endpoint-sensitivity':endpoints,
            'adjacent-transitions':adjacent,'figure-concentration':[concentration]}


def identity_candidates(pairs, frame, system):
    signatures=[]
    for row in frame[frame.dataset_index.eq(0)].itertuples():
        diag=json.loads(row.diagnostics)
        # This reproduces the declared phenotype-profile screen. A newer signed
        # input audit does not silently redefine its historical selection rule.
        terms=diag.get('source_hpo_ids',diag.get('phenotype_input',{}).get('source_observed_hpo_ids'))
        if terms is None:continue
        signatures.append(dict(patient_id=row.patient_id,phenotype_terms=';'.join(sorted(set(terms)))))
    result=[]
    if not signatures:return result
    joined=pairs.merge(pd.DataFrame(signatures),on='patient_id',validate='one_to_one')
    for row in joined.to_dict('records'):
        text=row['gene']+'\n'+row['disease_ids_baseline']+'\n'+row['phenotype_terms']
        row['signature']=hashlib.sha256(text.encode()).hexdigest()
        result.append(row)
    groups=pd.DataFrame(result).groupby('signature')
    return [dict(system=system,signature=signature,patient_id=r.patient_id,gene=r.gene,publication=r.publication_cluster,
                 status='matching_profiles_not_proof_of_same_person')
            for signature,group in groups if group.publication_cluster.nunique()>1 for r in group.itertuples()]


def input_receipts(patient_root):
    roster=defaultdict(list)
    for path in sorted(Path(patient_root).glob('**/inputs/*/manifest.json')):
        row=main.read_json(path)
        if 'vcf_sha256' not in row or 'background' not in row:continue
        row=dict(row,receipt_sha256=main.sha(path))
        roster[(row['patient_id'],row['vcf_sha256'])].append(row)
    main.require(roster,'Fresh preparation receipts missing; do not use an old background roster')
    return roster


def donors(pairs, frame, system, roster, *, draws=main.DRAWS):
    assignments=[]
    for pid,group in frame.groupby('patient_id',sort=True):
        hashes={json.loads(x)['input_sha256'] for x in group.diagnostics}
        main.require(len(hashes)==1,'Patient VCF changed across releases')
        checksum=next(iter(hashes));matches=roster.get((pid,checksum),[])
        main.require(matches,'No preparation receipt for consumed VCF: '+pid)
        signatures={(r['background']['sample'],r['background_sha256']) for r in matches}
        main.require(len(signatures)==1,'Ambiguous background identity')
        donor,digest=next(iter(signatures))
        assignments.append(dict(patient_id=pid,background_sample=donor,background_sha256=digest,consumed_vcf_sha256=checksum,
            population=matches[0]['background']['population'],superpopulation=matches[0]['background']['superpopulation'],
            receipt_sha256=';'.join(sorted({r['receipt_sha256'] for r in matches}))))
    joined=pairs.merge(pd.DataFrame(assignments),on='patient_id',validate='one_to_one')
    change=np.column_stack([joined[f'top{k}_credit_latest']-joined[f'top{k}_credit_baseline'] for k in main.KS])
    label=system+'\nbackground_sensitivity\n'+'\n'.join(sorted(joined.patient_id))
    low,high,count=main.interval(change,joined.background_sample,label,draws=draws)
    sizes=joined.groupby('background_sample').size()
    summary=[dict(system=system,top_k=k,n=len(joined),donors=count,smallest_donor_group=int(sizes.min()),
        median_donor_group=float(sizes.median()),largest_donor_group=int(sizes.max()),difference_pp=100*change[:,i].mean(),
        ci_low_pp=low[i],ci_high_pp=high[i],scope='Separate donor-cluster sensitivity, not joint donor/publication clustering')
        for i,k in enumerate(main.KS)]
    return assignments,summary


def signed_inputs(frame, system):
    rows=[]
    for pid,group in frame.groupby('patient_id',sort=True):
        signatures=set()
        for row in group.itertuples():
            diag=json.loads(row.diagnostics)
            sign=diag.get('phenotype_input')
            main.require(sign is not None,'Signed phenotype provenance missing from native diagnostics')
            observation=tuple(sorted(sign['source_observed_hpo_ids']))
            negative=tuple(sorted(sign['source_excluded_hpo_ids']))
            signatures.add((observation,negative,sign['negative_terms_supported']))
            if system=='lirical':
                inputs=diag['native_inputs']
                expected=sign['native_expected']
                main.require(not expected['has_errors'],'Native sanitizer rejected source observations')
                for field in ('observedPhenotypicFeatures','excludedPhenotypicFeatures'):
                    encode=lambda t:json.dumps(t,sort_keys=True)
                    main.require(Counter(map(encode,inputs[field]))==Counter(map(encode,expected['native_analysis_data'][field])),
                                 'Native signs differ from independently sanitized source')
        main.require(len(signatures)==1,'Patient phenotype signs changed across releases')
        positive,negative,used=next(iter(signatures))
        main.require(used == (system=='lirical'),'Unexpected system phenotype capability')
        rows.append(dict(system=system,patient_id=pid,observed_terms=len(positive),excluded_terms=len(negative),
                         negatives_used=used,observations=len(group)))
    return rows


def run(native_root,patient_root,output,*,draws=main.DRAWS):
    native_root,output=Path(native_root),Path(output)
    pairs={};frames={};inputs={};flagged=[]
    for system in main.SYSTEMS:
        roots=list((native_root/system).glob('*/results.sqlite'))
        main.require(len(roots)==1,'Ambiguous native run: '+system)
        pair,frame,_,_,statuses,hashes=main.read_native(roots[0].parent,system)
        pairs[system],frames[system],inputs[system]=pair,frame,hashes
        if system=='exomiser' and pair.patient_id.str.startswith('PMID_29290338_').any():
            import fresh_nf1
            for name,value in fresh_nf1.calculate(pair,frame,statuses).items():main.save_csv(output/system/(name+'.csv'),value)
        flagged.extend(identity_candidates(pair,frame,system))
        for name,value in longitudinal(pair,frame,system,draws=draws).items():main.save_csv(output/system/(name+'.csv'),value)
        main.save_csv(output/system/'signed-inputs.csv',signed_inputs(frame,system))
    main.save_csv(output/'identity-candidates.csv',flagged)
    ids={r['patient_id'] for r in flagged};summary=[]
    roster=input_receipts(patient_root)
    for system,pair in pairs.items():
        selected=pair[~pair.patient_id.isin(ids)]
        if selected.publication_cluster.nunique()>1:
            summary.extend(main.summarize(selected,system,'excluding_identity_audit_candidates',draws=draws))
        if system in ('exomiser','lirical'):
            assignments,estimates=donors(pair,frames[system],system,roster,draws=draws)
            main.save_csv(output/system/'background-assignments.csv',assignments)
            main.save_csv(output/system/'donor-sensitivity.csv',estimates)
        if system=='exomiser':
            nf1=pair[pair.gene_symbol.eq('NF1')]
            main.save_csv(output/system/'nf1-pairs.csv',nf1)
            main.save_csv(output/system/'nf1-transitions.csv',frames[system][frames[system].patient_id.isin(nf1.patient_id)])
            selected=pair[~pair.patient_id.str.startswith('PMID_29290338_')]
            if selected.publication_cluster.nunique()>1:summary.extend(main.summarize(selected,system,'excluding_NF1_publication',draws=draws))
    main.save_csv(output/'sensitivity-summary.csv',summary)
    generated={p.relative_to(output).as_posix():main.sha(p) for p in sorted(output.rglob('*')) if p.is_file() and p.name!='verification.json'}
    report=dict(status='passed',inputs=inputs,code_sha256=main.sha(Path(__file__)),outputs=generated,draws=draws,
        identity_candidate_patients=len(ids),interpretation='Profile similarity is not patient identity; donor sensitivity is conditional on semi-synthetic inputs')
    main.save_json(output/'verification.json',report)
    return report


def verify(native_root,patient_root,output):
    output=Path(output);expected=main.read_json(output/'verification.json')
    actual={p.relative_to(output).as_posix():main.sha(p) for p in output.rglob('*') if p.is_file() and p.name!='verification.json'}
    main.require(actual==expected['outputs'],'Supplement output coverage or hashes differ')
    with tempfile.TemporaryDirectory(prefix='fairbench-supplement-') as temp:
        observed=run(native_root,patient_root,Path(temp)/'output',draws=expected['draws'])
    main.require(observed==expected,'Supplement recalculation differs')
    return dict(status='passed',recalculated_files=len(actual))


def main_cli():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--native-root',type=Path,default=Path('/repository/results/native/main'))
    p.add_argument('--patient-root',type=Path,default=Path('/repository/data/patients'))
    p.add_argument('--output',type=Path,default=Path('/output/supplement'))
    p.add_argument('--verify',action='store_true')
    args=p.parse_args();f=verify if args.verify else run
    report=f(args.native_root,args.patient_root,args.output)
    print(json.dumps(dict(status=report['status'])))


if __name__=='__main__':main_cli()
