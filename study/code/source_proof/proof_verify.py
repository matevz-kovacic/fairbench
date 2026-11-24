"""Check source accounting and selected full diagnostic traces against new runs.

Native components are insufficient to claim that a full diagnostic run used a
component. This verifier requires the captured full output, unchanged input and
resource hashes, exact rank/tie agreement and exact component agreement.
"""
import argparse
import json
from pathlib import Path
import sys

import pandas as pd

sys.path.insert(0,'/opt/analysis')
import fresh_analysis as native
from proof_stats import accounting
from source_audit.fresh import unpack_checked, content_hashes, compare_rank
from source_audit.integrity import safe_path

TARGETS={
 'exomiser':{'PMID_38977784_F01_II_1','PMID_39003500_Family_1_individual_1','PMID_29290338_Family_BRA_R38_individual_RS'},
 'lirical':{'PMID_39003500_Family_1_individual_1','PMID_38977784_F01_II_1','PMID_38991538_Individual_10_PMGRC_388_388_0'},
}
# The NAV3 ratio exactly as LIRICAL returns it. The supplement prints it to sixteen
# significant digits, 3.282387540479688; read back as a number that text is the
# neighbouring double, so the printed form must never be the value tested here.
NAV3_LIKELIHOOD_RATIO=3.2823875404796876


def checked_report(folder, name='verification.json'):
    report=native.read_json(folder/name)
    native.require(report.get('status')=='passed','Unverified proof stage')
    for path,digest in report.get('outputs',{}).items():
        native.require(native.sha(safe_path(folder,path))==digest,'Proof stage output changed: '+path)
    return report


def lirical_parity(pid, payload, components):
    data=json.loads(payload)
    keys=['patient_id','disease_id','query_sign','query_hpo_id']
    native.require(not components.duplicated(keys).any(),'Duplicate signed native component')
    index=components.set_index(keys)
    available=set(zip(components.patient_id,components.disease_id))
    compared=0
    for disease in data['analysisResults']:
        did=disease['diseaseId']
        if (pid,did) not in available:continue
        for sign,name in (('observed','observedPhenotypicFeatures'),('excluded','excludedPhenotypicFeatures')):
            for term in disease[name]:
                row=index.loc[(pid,did,sign,term['query'])]
                native.require(row.match_type==term['matchType'] and row.matching_hpo_id==term['match'] and
                               float(row.likelihood_ratio)==term['lr'],'LIRICAL full/component scoring mismatch')
                compared+=1
    native.require(compared>0,'No full-output LIRICAL components compared')
    return dict(components_compared=compared,causal_gene_in_full_output=True)


def exomiser_parity(pid, gene, payload, components):
    rows=[json.loads(line) for line in payload.splitlines() if line.strip()]
    held=[r for r in rows if str(r['geneIdentifier']['entrezId'])==str(gene)]
    native.require(len(held)<=1,'Ambiguous full-output causal gene')
    models=compared=0
    for result in held:
        for evidence in result['priorityResults']['HIPHIVE_PRIORITY']['phenotypeEvidence']:
            model=evidence['model']
            if model['organism']!='HUMAN':continue
            disease=model['disease']['diseaseId']
            subset=components[components.patient_id.eq(pid)&components.disease_id.eq(disease)]
            native.require(len(subset)>0 and set(subset.model_score.astype(float))=={evidence['score']},
                           'Exomiser full/component model score mismatch')
            expected=[(m['query']['id'],m['match']['id'],m['lcs']['id'],m['ic'],m['simj'],m['score'])
                      for m in evidence['bestPhenotypeMatches']]
            actual=[(r['query'],r['match'],r['lcs'],float(r['ic']),float(r['simj']),float(r['term_score']))
                    for r in subset.to_dict('records')]
            native.require(sorted(expected)==sorted(actual),'Exomiser full/component term mismatch')
            models+=1;compared+=len(expected)
    return dict(components_compared=compared,human_models_compared=models,causal_gene_in_full_output=bool(held))


def traces(system, runs, trace_root, component_root):
    roots=list((runs/system).glob('*/results.sqlite'))
    native.require(len(roots)==1,'Ambiguous new primary run')
    pairs,frame,_,_,statuses,identities=native.read_native(roots[0].parent,system)
    states={r.dataset_id:json.loads(r.status) for r in statuses.itertuples()}
    current=frame.set_index(['patient_id','dataset_id'])
    final=set(pairs.dataset_id_latest);native.require(len(final)==1,'Ambiguous final release')
    final=next(iter(final));folder=component_root/system/final
    checked_report(folder)
    components=pd.read_csv(folder/'native-components.tsv',sep='\t',keep_default_na=False,float_precision='round_trip')
    comparisons=[];seen=set()
    for path in sorted((trace_root/system/'attempts').glob('*/receipt.json')):
        receipt=native.read_json(path);pid=receipt['patient_id']
        native.require(pid in TARGETS[system] and pid not in seen,'Unplanned or duplicate native trace')
        seen.add(pid)
        native.require(receipt['status']=='native_return_validated' and receipt['system']==system and receipt['dataset_id']==final,
                       'Trace not validated at final primary state')
        primary=current.loc[(pid,final)].to_dict()
        diagnostic=json.loads(primary['diagnostics'])
        native.require(receipt['input_sha256']==diagnostic['input_sha256'],'Captured patient VCF changed')
        native.require(native.sha(path.parent/'candidates.json')==receipt['candidates_sha256'],'Captured candidates changed')
        compare_rank(native.read_json(path.parent/'candidates.json'),primary)
        for identity in receipt['files'].values():unpack_checked(path.parent,identity)
        snapshot_path=safe_path(trace_root/system,receipt['snapshot_path'])
        native.require(native.sha(snapshot_path)==receipt['snapshot_sha256'],'Captured resource receipt changed')
        snapshot=native.read_json(snapshot_path)
        primary_normalization=states[final]['conversion' if system=='exomiser' else 'provenance']
        hashes=content_hashes(primary_normalization)
        native.require(hashes and hashes==content_hashes(snapshot['normalization']),'Trace resources differ from primary run')
        for identity in snapshot['files'].values():unpack_checked(snapshot_path.parent,identity)
        payload=unpack_checked(path.parent,receipt['files']['native-output'])
        if system=='lirical':
            native.require(json.loads(payload)['analysisData']==receipt['diagnostics']['native_inputs'],'Native signed inputs changed')
            comparison=lirical_parity(pid,payload,components)
        else:
            comparison=exomiser_parity(pid,diagnostic['expected_gene']['entrez_id'],payload,components)
        comparisons.append(dict(system=system,patient_id=pid,dataset_id=final,primary_rank_and_credits_match=True,
            trace_receipt_sha256=native.sha(path),native_output_sha256=receipt['files']['native-output']['raw_sha256'],**comparison))
    native.require(seen==TARGETS[system],'Planned full diagnostic traces missing')
    native.require(sum(r['components_compared'] for r in comparisons)>0,'Vacuous native component parity')
    return comparisons,identities


def run(runs,trace_root,component_root,profiles,output):
    runs,trace_root,component_root,profiles,output=map(Path,(runs,trace_root,component_root,profiles,output))
    profiles_report=checked_report(profiles)
    comparisons=[];inputs={};table=[];coverage=[]
    for system in native.SYSTEMS:
        roots=list((runs/system).glob('*/results.sqlite'))
        native.require(len(roots)==1,'Ambiguous native study')
        pairs,records,_,_,_,identities=native.read_native(roots[0].parent,system)
        if system in ('exomiser','lirical'):
            report=checked_report(component_root/system)
            native.require(report['scope']=='all_evaluated_releases' and
                {r['dataset_id'] for r in report['snapshots']}==set(records.dataset_id),'Incomplete evaluated-release source audit')
            native.require(report['native_input_hashes']==identities,'Components use different primary measurements')
            for state in report['snapshots']:checked_report(component_root/system/state['dataset_id'])
            final=pairs.dataset_id_latest.unique();native.require(len(final)==1,'Ambiguous final release')
            cases=pd.read_csv(component_root/system/final[0]/'cases.csv',keep_default_na=False,float_precision='round_trip')
            if system=='exomiser':mask=cases.support_group.eq('exclusive_recorded_support_present')
            else:mask=cases.support_presence.eq('exclusive_support_present')
            comparison,hashes=traces(system,runs,trace_root,component_root)
            comparisons.extend(comparison);inputs[system]=hashes
        else:
            native.require(profiles_report['native_runs'][system]['hashes']==identities,'Profile audit uses different primary run')
            cases=pd.read_csv(profiles/f'cases-{system}.csv',keep_default_na=False,float_precision='round_trip')
            cases=cases.rename(columns={'publication_cluster':'publication','top1_credit_baseline':'baseline_top1','top1_credit_latest':'final_top1'})
            mask=cases.category.isin(['all_exclusive','some_exclusive'])
        native.require(cases.patient_id.is_unique and set(cases.patient_id)==set(pairs.patient_id),'Source-accounting cohort differs')
        joined=cases.set_index('patient_id').loc[pairs.patient_id]
        native.require(np_equal(joined.baseline_top1,pairs.top1_credit_baseline) and np_equal(joined.final_top1,pairs.top1_credit_latest),
                       'Source accounting credits differ from fresh primary outputs')
        cases['exposure']=mask.map({True:'at_least_one_exclusive_assertion',False:'no_exclusive_assertion_traced'})
        summary,draws=accounting(cases,'exposure',system)
        table.extend(dict(**r,system=system,whole_cohort_n=len(cases),draws_sha256=draws) for r in summary)
        coverage.append(dict(system=system,cases=len(cases),publications=cases.publication.nunique(),evaluated_releases=records.dataset_id.nunique()))
    # The illustrative LR is a reported empirical claim, not a tolerance on a
    # guessed mechanism. Require its exact native query/source witness.
    final=native.read_json(component_root/'lirical/verification.json')['snapshots'][-1]['dataset_id']
    witnesses=pd.read_csv(component_root/'lirical'/final/'native-source-witnesses.csv',keep_default_na=False,float_precision='round_trip')
    witness=witnesses[witnesses.patient_id.eq('PMID_38977784_F01_II_1') & witnesses.disease_id.eq('OMIM:621182') &
        witnesses.query_sign.eq('observed') & witnesses.query_hpo_id.eq('HP:0000486') & witnesses.exclusive.eq(True)]
    native.require(len(witness)==1 and float(witness.iloc[0].likelihood_ratio)==NAV3_LIKELIHOOD_RATIO,'NAV3 native witness changed')
    native.save_csv(output/'publication-support.csv',table)
    native.save_csv(output/'native-parity.csv',comparisons)
    native.save_csv(output/'coverage.csv',coverage)
    native.save_csv(output/'lirical-illustrative-witness.csv',witness)
    report=dict(status='passed',primary_inputs=inputs,code_sha256=native.sha(Path(__file__)),
        full_native_traces=len(comparisons),resource_removal_performed=False,
        outputs={n:native.sha(output/n) for n in ('publication-support.csv','native-parity.csv','coverage.csv','lirical-illustrative-witness.csv')},
        scope='Four-system source accounting and selected full-output/component parity; does not estimate a causal accuracy fraction')
    native.save_json(output/'verification.json',report)
    return report


def np_equal(a,b):
    return list(a)==list(b)


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--runs',type=Path,default=Path('/runs'))
    p.add_argument('--traces',type=Path,default=Path('/traces'))
    p.add_argument('--components',type=Path,default=Path('/components'))
    p.add_argument('--profiles',type=Path,default=Path('/output/profiles'))
    p.add_argument('--output',type=Path,default=Path('/output/combined'))
    args=p.parse_args();result=run(args.runs,args.traces,args.components,args.profiles,args.output)
    print(json.dumps(dict(status=result['status'],native_traces=result['full_native_traces'])))


if __name__=='__main__':main()
