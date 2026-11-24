"""Account for paired changes across adjacent, actually evaluated resources."""
import json,sqlite3
from pathlib import Path
import pandas as pd
from lirical_cohort import accounting,sha
P=Path(__file__).resolve().parent;ROOT=P.parent
plan=json.loads((P/'all-snapshots/plan.json').read_text())['systems']['exomiser']['snapshots']
out=P/'all-snapshots/exomiser-analysis'
with sqlite3.connect((ROOT/'primary-comparison/exomiser/results.sqlite').resolve().as_uri()+'?mode=ro',uri=True) as db:
    archive_ids={d:{a['component']:a['sha256'] for a in json.loads(s)['acquisition']['archives']}
                 for d,s in db.execute('select dataset_id,status from datasets')}
rows=[];checks=[];pending=[]
for before,after in zip(plan,plan[1:]):
    a=out/before['dataset_id']/'cases.csv';b=out/after['dataset_id']/'cases.csv'
    if not a.exists() or not b.exists():pending.append([before['dataset_id'],after['dataset_id']]);continue
    pair=pd.read_csv(a,keep_default_na=False,float_precision='round_trip').merge(
        pd.read_csv(b,keep_default_na=False,float_precision='round_trip'),
        on=['patient_id','publication'],suffixes=('_before','_after'),validate='one_to_one')
    groups=[]
    for r in pair.to_dict('records'):
        if not r['source_version_traceable_before'] or not r['source_version_traceable_after']:
            groups.append('source_transition_unresolved');continue
        old=int(r['exclusive_source_pairs_before'])>0;new=int(r['exclusive_source_pairs_after'])>0
        groups.append('new_exclusive_support' if new and not old else 'exclusive_support_both' if new and old else
                      'exclusive_support_no_longer_traced' if old else 'exclusive_support_neither')
    pair['transition']=groups;pair['all_patients']='all_paired_patients'
    pair['baseline_top1']=pair.final_top1_before;pair['final_top1']=pair.final_top1_after
    def hashes(spec,phenotype):
        return {h for k,h in archive_ids[spec['dataset_id']].items() if k.endswith('_phenotype')==phenotype}
    changes={name:hashes(before,pheno)!=hashes(after,pheno) for name,pheno in [('phenotype',True),('genome',False)]}
    for column in ['transition','all_patients']:
        part,draws=accounting(pair,column,before['dataset_id']+'__'+after['dataset_id'])
        for r in part:r.update(before=before['dataset_id'],after=after['dataset_id'],paired_n=len(pair),
            changed_components=';'.join(k for k,v in changes.items() if v),draws_sha256=draws)
        rows.extend(part)
    checks.append(dict(before=before['dataset_id'],after=after['dataset_id'],patients=len(pair),changed_components=changes,
                       input_sha256=[sha(a),sha(b)]))
if rows:pd.DataFrame(rows).to_csv(out/'adjacent-release-accounting.csv',index=False)
(out/'adjacent-release-verification.json').write_text(json.dumps(dict(status='completed_available_transitions',
    transitions=len(checks),checks=checks,pending=pending,code_sha256=sha(Path(__file__)),
    scope='Observed paired resource contrasts; source-transition groups are descriptive, not causal fractions.'),indent=2)+'\n')
print('Adjacent Exomiser transitions accounted:',len(checks),'of',len(plan)-1)
