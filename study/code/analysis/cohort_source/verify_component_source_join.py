"""Rejoin native matches to the independently checked phenotype witnesses."""
import hashlib,json
from pathlib import Path
import pandas as pd
P=Path(__file__).resolve().parent;OUT=P/'exomiser-components'


def main():
    native=pd.read_csv(OUT/'components.tsv',sep='\t',keep_default_na=False,float_precision='round_trip')
    native=native[native.status.eq('native_component')].copy()
    native['model_score']=pd.to_numeric(native.model_score);native['term_score']=pd.to_numeric(native.term_score)
    sources=pd.read_csv(P/'exomiser-phenotype/source-witnesses.csv',keep_default_na=False)
    assert not sources.duplicated(['patient_id','disease_id','hpo_id']).any()
    expected=native.merge(sources[['patient_id','disease_id','hpo_id','recorded_support','exclusive']],
        left_on=['patient_id','disease_id','match'],right_on=['patient_id','disease_id','hpo_id'],how='inner',validate='many_to_one')
    maximum=native.groupby('patient_id').model_score.max()
    expected['in_best_human_model']=expected.model_score.eq(expected.patient_id.map(maximum))
    actual=pd.read_csv(OUT/'source-linked-components.csv',keep_default_na=False,float_precision='round_trip')
    columns=['patient_id','model_id','disease_id','query','match','model_score','term_score','recorded_support','exclusive','in_best_human_model']
    def keys(frame):return sorted(tuple(r[k] for k in columns) for r in frame.to_dict('records'))
    assert keys(expected)==keys(actual)
    cases=pd.read_csv(OUT/'cases.csv',keep_default_na=False,float_precision='round_trip')
    native_cases=pd.read_csv(P/'exomiser-phenotype/cases.csv',keep_default_na=False,float_precision='round_trip')
    pd.testing.assert_frame_equal(cases[native_cases.columns].sort_values('patient_id').reset_index(drop=True),
                                 native_cases.sort_values('patient_id').reset_index(drop=True))
    positive=expected[expected.term_score.gt(0)]
    best=positive[positive.in_best_human_model]
    best_ids=set(best.patient_id);all_ids=set(positive.patient_id);exclusive_ids=set(best[best.exclusive].patient_id)
    for row in cases.itertuples():
        group=('no_native_human_profile' if row.support_group=='no_human_profile' else
            'exclusive_source_match_in_best_human_model' if row.patient_id in exclusive_ids else
            'mixed_source_match_in_best_human_model' if row.patient_id in best_ids else
            'source_match_only_in_other_human_models' if row.patient_id in all_ids else
            'no_positive_source_linked_human_match_traced')
        assert row.native_human_match_group==group
    result=dict(status='passed',source_linked_components=len(actual),patients=len(cases),disagreements=0,
                verifier_sha256=hashlib.sha256(Path(__file__).read_bytes()).hexdigest())
    from verification_output import write_record
    write_record(OUT/'independent-join-verification.json',result);print(json.dumps(result,indent=2))


if __name__=='__main__':main()
