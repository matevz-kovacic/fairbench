"""Join native human-model matches to recorded support; keep ranking scope explicit."""
import csv,json
from collections import defaultdict
from pathlib import Path
import pandas as pd
from lirical_cohort import reference_set,sha,require,accounting
P=Path(__file__).resolve().parent;OUT=P/'exomiser-components'


def main():
    receipt=json.loads((OUT/'native-verification.json').read_text())
    require(receipt['status']=='verified' and sha(OUT/'components.tsv')==receipt['output_sha256'],'Unverified component output')
    components=pd.read_csv(OUT/'components.tsv',sep='\t',keep_default_na=False,float_precision='round_trip')
    cases=pd.read_csv(P/'exomiser-phenotype/cases.csv',keep_default_na=False,float_precision='round_trip')
    require(set(components.patient_id)==set(cases.patient_id),'Incomplete cohort component coverage')
    support=defaultdict(set)
    with (P/'inputs/exomiser-sources/phenotype-2026-01-08.hpoa').open(encoding='utf-8-sig') as f:
        for r in csv.DictReader((line for line in f if not line.startswith('#')),delimiter='\t'):
            if not r['qualifier'] and r['aspect']=='P':support[r['database_id'],r['hpo_id']].update(reference_set(r['reference']))
    profiles=defaultdict(set)
    with (P/'all-snapshots/2602-native-human-profiles.tsv').open() as f:
        for r in csv.DictReader(f,delimiter='\t'):profiles[r['GENE_ID'],r['DISEASE_ID']].update(r['HP_ID'].split(','))
    pubs=cases.set_index('patient_id').publication.to_dict()
    native=components[components.status.eq('native_component')].copy()
    native['model_score']=pd.to_numeric(native.model_score);native['term_score']=pd.to_numeric(native.term_score)
    maxima=native.groupby('patient_id').model_score.max().to_dict()
    rows=[]
    for r in native.to_dict('records'):
        gene=str(r['gene_id']);term=r['match'];pid=r['patient_id'];disease=r['disease_id']
        if r['term_score']>0:require(term in profiles[gene,disease],'Positive native match is outside the model profile')
        refs=support.get((disease,term),set())
        if pubs[pid] not in refs:continue
        rows.append(dict(**r,recorded_support=';'.join(sorted(refs)),exclusive=(refs=={pubs[pid]}),
            positive_term_score=(r['term_score']>0),in_best_human_model=(r['model_score']==maxima[pid])))
    witnesses=pd.DataFrame(rows);witnesses.to_csv(OUT/'source-linked-components.csv',index=False)
    positive=witnesses[witnesses.positive_term_score]
    best=positive[positive.in_best_human_model]
    any_ids=set(positive.patient_id);best_ids=set(best.patient_id)
    exclusive_ids=set(best[best.exclusive].patient_id)
    cases['native_human_match_group']=[('no_native_human_profile' if r.support_group=='no_human_profile' else
        'exclusive_source_match_in_best_human_model' if r.patient_id in exclusive_ids else
        'mixed_source_match_in_best_human_model' if r.patient_id in best_ids else
        'source_match_only_in_other_human_models' if r.patient_id in any_ids else
        'no_positive_source_linked_human_match_traced') for r in cases.itertuples()]
    cases.to_csv(OUT/'cases.csv',index=False)
    summary,draws=accounting(cases,'native_human_match_group','native_human_component_endpoint')
    pd.DataFrame(summary).to_csv(OUT/'summary.csv',index=False)
    result=dict(status='completed',patients=len(cases),native_component_rows=len(native),
        source_linked_component_rows=len(witnesses),patients_with_positive_source_linked_match=len(any_ids),
        patients_with_source_linked_best_human_model=len(best_ids),patients_with_exclusive_source_linked_best_human_model=len(exclusive_ids),
        ranked_patients_with_source_linked_best_human_model=int((cases.patient_id.isin(best_ids)&cases.final_outcome.eq('ranked')).sum()),
        not_ranked_patients_with_source_linked_best_human_model=int((cases.patient_id.isin(best_ids)&cases.final_outcome.eq('not_ranked')).sum()),
        draws_sha256=draws,code_sha256=sha(Path(__file__)),outputs={n:sha(OUT/n) for n in ['source-linked-components.csv','cases.csv','summary.csv']},
        scope='Native human-model calculations on exact patient inputs. Whole-gene ranking combines additional evidence; source-linked matches need not determine its final score or rank. No removal experiment.')
    (OUT/'accounting-verification.json').write_text(json.dumps(result,indent=2)+'\n');print(json.dumps(result,indent=2))


if __name__=='__main__':main()
