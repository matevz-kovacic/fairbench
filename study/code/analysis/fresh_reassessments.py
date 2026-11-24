"""Recalculate reassessment tables from newly completed native result folders."""
import argparse
import importlib.util
import json
from pathlib import Path
import sys
import tempfile

import numpy as np
import pandas as pd
import fresh_analysis as main

NATIVE_SOURCE=Path('/opt/native_analysis')
sys.path.insert(0,str(NATIVE_SOURCE))


def module(name,path):
    spec=importlib.util.spec_from_file_location(name,path)
    value=importlib.util.module_from_spec(spec);spec.loader.exec_module(value)
    return value


def completed(folder):
    record=main.read_json(folder/'complete.json')
    main.require(record['status']=='complete' and record.get('dry_run') is False,'Incomplete/pilot reassessment')
    if 'manifest_sha256' in record:
        main.require(main.sha(folder/'manifest.json')==record['manifest_sha256'],'Changed temporal manifest')
        for name,item in main.read_json(folder/'manifest.json').items():
            path=(folder/name).resolve()
            main.require(path.is_relative_to(folder.resolve()) and main.sha(path)==item['sha256'],'Changed temporal evidence')
        main.require(main.sha(folder/'summary.json')==record['summary_sha256'],'Changed temporal summary')
        return record
    for name,key in (('summary.json','summary_sha256'),('publication/manifest.json','publication_manifest_sha256')):
        main.require(main.sha(folder/name)==record[key],'Changed completed reassessment '+name)
    manifest=main.read_json(folder/'publication/manifest.json')
    items=manifest.get('sources',[])+manifest.get('artifacts',[])
    items += [item for item in manifest.values() if isinstance(item,dict) and 'path' in item and 'sha256' in item]
    for item in items:
        path=(folder/item['path']).resolve()
        main.require(path.is_relative_to(folder.resolve()) and main.sha(path)==item['sha256'],'Changed retained reassessment evidence')
    return record


def find_run(root,system):
    choices=[p.parent for p in (Path(root)/system).glob('*/complete.json')]
    main.require(len(choices)==1,'Expected one fresh complete reassessment: '+system)
    return choices[0]


def reconstructed(folder,system):
    completed(folder)
    rows=[json.loads(line) for line in (folder/'measurements.jsonl').read_text(encoding='utf-8').splitlines() if line]
    plan=main.read_json(folder/'plan.json')
    main.require(plan.get('dry_run') is False,'Software fixture cannot be a reassessment')
    calculator=module('reassessment_'+system,NATIVE_SOURCE/'original_benchmarks'/system/'reporting/analysis.py')
    calculator.validate(rows,plan)
    calculated=calculator.calculate(rows,plan)
    stored=pd.read_csv(folder/'publication/primary.csv',keep_default_na=False,float_precision='round_trip')
    actual=pd.DataFrame(calculated['primary'])
    keys=['cohort','target','top_k']
    main.require(not stored.duplicated(keys).any() and not actual.duplicated(keys).any(),'Duplicate reassessment summary')
    joined=stored.merge(actual,on=keys,suffixes=('_stored','_new'),validate='one_to_one',how='outer',indicator=True)
    main.require(joined._merge.eq('both').all(),'Different reassessment summary coverage')
    for field in ('n','publication_clusters','reference_percent','historical_percent','difference_pp','difference_ci_low_pp','difference_ci_high_pp'):
        a=pd.to_numeric(joined[field+'_stored'],errors='coerce');b=pd.to_numeric(joined[field+'_new'],errors='coerce')
        main.require(np.allclose(a,b,atol=1e-12,rtol=0,equal_nan=True),'Reassessment recomputation differs: '+field)
    fidelity=main.read_json(folder/'publication/fidelity.json')
    main.require(not fidelity['paper_accuracy_correction_supported'] and not fidelity['software_validation_only'],
                 'Incorrect reconstruction interpretation')
    summary=[]
    for r in calculated['primary']:
        summary.append(dict(system=system,cohort=r['cohort'],comparison='reconstructed_reference',target=r['target'],
            top_k=r['top_k'],n=r['n'],publications=r['publication_clusters'],reference_percent=r['reference_percent'],
            historical_percent=r['historical_percent'],difference_pp=r['difference_pp'],ci_low_pp=r['difference_ci_low_pp'],
            ci_high_pp=r['difference_ci_high_pp'],increased_credit=r['higher_reference_success_probability'],
            decreased_credit=r['higher_historical_success_probability'],ci_status=r['ci_status']))
    return summary,calculated['flow'],fidelity


def exomiser(folder):
    completed(folder);comparison=folder/'fairbench';completed(comparison)
    complete=main.read_json(comparison/'complete.json')
    patients=pd.read_csv(comparison/'publication/patients.tsv',sep='\t',float_precision='round_trip')
    summary=main.read_json(comparison/'summary.json')
    original={r['patient_id']:r for r in main.read_json(folder/'patients.json')['cases']}
    main.require(patients.patient_id.is_unique and len(patients)==summary['paired_cases'],'Incomplete Exomiser paired set')
    main.require((patients.original_rank.eq(patients.replayed_original_rank) |
                  (patients.original_rank.isna() & patients.replayed_original_rank.isna())).all(),
                 'Included reference rank did not reproduce')
    native_comparisons=[json.loads(line) for line in (folder/'native-comparisons.jsonl').read_text().splitlines() if line]
    main.require(len({r['patient_id'] for r in native_comparisons})==len(native_comparisons),'Duplicate reference reproduction')
    matched={r['patient_id'] for r in native_comparisons if r['all_gene_scores_and_ranks_match']}
    main.require(set(patients.patient_id)<=matched,'Unreproduced case retained in temporal reassessment')
    clusters=[main.cluster_label(original[p]['source_publication']) for p in patients.patient_id]
    changes=np.column_stack([patients.original_rank.le(k).astype(float)-patients.fairbench_rank.le(k).astype(float) for k in main.KS])
    low,high,count=main.interval(changes,clusters,'exomiser-reassessment')
    stored=pd.read_csv(comparison/'publication/accuracy.tsv',sep='\t').set_index('top_k')
    result=[]
    for i,k in enumerate(main.KS):
        before=patients.fairbench_rank.le(k);after=patients.original_rank.le(k)
        main.require(abs(stored.loc[k,'inflation_percentage_points']-100*changes[:,i].mean())<1e-9,'Stored Exomiser difference changed')
        result.append(dict(system='exomiser',cohort='PhEval public cases',comparison='reproduced_reference',target='gene',top_k=k,
            n=len(patients),publications=count,reference_percent=100*after.mean(),historical_percent=100*before.mean(),
            difference_pp=100*changes[:,i].mean(),ci_low_pp=low[i],ci_high_pp=high[i],
            increased_credit=int((changes[:,i]>0).sum()),decreased_credit=int((changes[:,i]<0).sum())))
    fidelity=dict(reference_cases=len(native_comparisons),reproduced_cases=len(matched),mismatches=len(native_comparisons)-len(matched),
        retained_cases=len(patients),reference_kind='native_deposited_score_and_rank_reproduction',
        full_reference_top1_percent=100*np.mean([r['published_rank'] is not None and r['published_rank']<=1 for r in native_comparisons]),
        mismatch_patients=sorted({r['patient_id'] for r in native_comparisons}-matched),
        scope='Paired retained-subset effect; not a correction of the published whole-cohort score')
    return result,[],fidelity


def run(root,output):
    root,output=Path(root),Path(output);summary=[];flow=[];fidelity={};inputs={}
    for system in ('exomiser','lirical','phen2disease'):
        folder=find_run(root,system)
        rows,counts,record=exomiser(folder) if system=='exomiser' else reconstructed(folder,system)
        summary.extend(rows);flow.extend(dict(system=system,**r) for r in counts);fidelity[system]=record
        inputs[system]={str(p.relative_to(folder)):main.sha(p) for p in sorted(folder.rglob('*')) if p.is_file() and p.suffix in ('.json','.jsonl','.csv','.tsv')}
    # The failed Phen2Gene reference reconstruction remains a reported check,
    # never a fourth quantitative temporal comparison in the manuscript.
    folder=find_run(root,'phen2gene');completed(folder)
    record=main.read_json(folder/'publication/fidelity.json')
    main.require(record['software_validation_only'] is False,'Pilot Phen2Gene fidelity record')
    main.require(record['deposited_patient_results_reproduced']+record['released_replay_mismatches']==record['measured_entries'],
                 'Incomplete Phen2Gene released-output check')
    scoring=module('released_phen2gene_scoring',NATIVE_SOURCE/'original_benchmarks/phen2gene/measurement/scoring.py')
    observed=[json.loads(line) for line in (folder/'measurements.jsonl').read_text().splitlines() if line]
    plan=main.read_json(folder/'plan.json')
    main.require(len({r['patient_id'] for r in observed})==len(observed) and
        {r['patient_id'] for r in observed}=={j['patient']['patient_id'] for j in plan['jobs']},'Incomplete Phen2Gene case coverage')
    main.require(not plan['dry_run'] and all(not r['software_test_only'] for r in observed),'Phen2Gene pilot is not cohort evidence')
    reproduced=sum(scoring.replay_matches(r['reference_check']) for r in observed)
    main.require(len(observed)==record['measured_entries'] and reproduced==record['deposited_patient_results_reproduced'],
                 'Phen2Gene fidelity count differs from case-level native checks')
    controls=main.read_json(folder/'states/rebuilt_reference.json')['checks']
    comparisons=[r.get('released_comparison',{}) for r in controls]
    equal=bool(comparisons) and all(r.get('released_term_present') and r.get('same_raw_scores') and
        r.get('same_candidate_identities') and r.get('released_weight')==r.get('rebuilt_weight') for r in comparisons)
    main.require(record['rebuilt_terms_checked']==len(controls) and record['all_rebuilt_terms_match_released']==equal,
                 'Phen2Gene regenerated-term conclusion differs from retained checks')
    fidelity['phen2gene']=record
    inputs['phen2gene']={n:main.sha(folder/n) for n in ('complete.json','publication/fidelity.json',
        'publication/manifest.json','measurements.jsonl','plan.json','states/rebuilt_reference.json')}
    main.save_csv(output/'reassessment-summary.csv',summary);main.save_csv(output/'reassessment-flow.csv',flow)
    main.save_json(output/'reassessment-fidelity.json',fidelity)
    report=dict(status='passed',inputs=inputs,code_sha256=main.sha(Path(__file__)),
        outputs={n:main.sha(output/n) for n in ('reassessment-summary.csv','reassessment-flow.csv','reassessment-fidelity.json')})
    main.save_json(output/'verification.json',report);return report


def verify(root,output):
    expected=main.read_json(Path(output)/'verification.json')
    for name,digest in expected['outputs'].items():main.require(main.sha(Path(output)/name)==digest,'Changed reassessment output')
    with tempfile.TemporaryDirectory(prefix='fairbench-reassessment-') as tmp:actual=run(root,Path(tmp)/'output')
    main.require(actual==expected,'Reassessment recalculation differs')
    return dict(status='passed')


if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--root',type=Path,default=Path('/repository/results/native/reassessments'))
    p.add_argument('--output',type=Path,default=Path('/output/reassessments'))
    p.add_argument('--verify',action='store_true');args=p.parse_args()
    result=(verify if args.verify else run)(args.root,args.output)
    print(json.dumps(dict(status=result['status'])))
