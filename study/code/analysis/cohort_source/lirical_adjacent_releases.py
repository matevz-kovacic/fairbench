"""Pair adjacent snapshots on the same patients; annotate changed resources.

This is an observed resource-update contrast, not a source-removal experiment.
Grouping by source exposure describes where the contrast occurs, without
identifying the counterfactual effect of individual assertions.
"""
import json,sqlite3
from pathlib import Path
import pandas as pd
from lirical_cohort import accounting,sha,require
P=Path(__file__).resolve().parent;ROOT=P.parent
plan=json.loads((P/'all-snapshots/plan.json').read_text())['systems']['lirical']['snapshots']
with sqlite3.connect((ROOT/'primary-comparison/lirical/results.sqlite').resolve().as_uri()+'?mode=ro',uri=True) as db:
    source={d:json.loads(s)['provenance'] for d,s in db.execute('select dataset_id,status from datasets')}
output=[];checks=[]
for before,after in zip(plan,plan[1:]):
    left=pd.read_csv(P/'all-snapshots/lirical'/before['dataset_id']/'cases.csv',keep_default_na=False,float_precision='round_trip')
    right=pd.read_csv(P/'all-snapshots/lirical'/after['dataset_id']/'cases.csv',keep_default_na=False,float_precision='round_trip')
    paired=left.merge(right,on=['patient_id','publication'],suffixes=('_before','_after'),validate='one_to_one')
    b=paired.exclusive_source_assertions_before.gt(0);a=paired.exclusive_source_assertions_after.gt(0)
    paired['transition']=['new_exclusive_support' if x and not y else 'exclusive_support_both' if x and y else
        'exclusive_support_no_longer_traced' if y else 'exclusive_support_neither' for x,y in zip(a,b)]
    paired['baseline_top1']=paired.final_top1_before;paired['final_top1']=paired.final_top1_after
    paired['all_patients']='all_paired_patients'
    changes={name:source[before['dataset_id']][name]['source']['sha256']!=source[after['dataset_id']][name]['source']['sha256']
        for name in ['genome','hp.json','phenotype.hpoa','genes_to_disease.txt']}
    for column in ['transition','all_patients']:
        rows,draws=accounting(paired,column,before['dataset_id']+'__'+after['dataset_id'])
        for row in rows:row.update(before=before['dataset_id'],after=after['dataset_id'],paired_n=len(paired),
            changed_components=';'.join(k for k,v in changes.items() if v),draws_sha256=draws)
        output.extend(rows)
    checks.append(dict(before=before['dataset_id'],after=after['dataset_id'],paired_n=len(paired),changed_components=changes))
pd.DataFrame(output).to_csv(P/'all-snapshots/lirical/adjacent-release-accounting.csv',index=False)
(P/'all-snapshots/lirical/adjacent-release-verification.json').write_text(json.dumps(dict(status='completed',
    transitions=len(checks),checks=checks,code_sha256=sha(Path(__file__)),
    scope='Paired observed update contrasts. Source groups are descriptive and do not isolate source-specific causal effects.'),indent=2)+'\n')
print(pd.DataFrame(output).query("before=='hg38_2026-01-08' and after=='hg38_2026-02-16'")[[
    'category','patients','baseline_pct','final_pct','temporal_contribution_pp','temporal_ci_low','temporal_ci_high','changed_components']].to_string(index=False))
