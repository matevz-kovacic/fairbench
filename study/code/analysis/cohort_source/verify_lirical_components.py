"""Bind native component outputs to source rows and selected full-run evidence.

A matchingTerm field is not by itself a source witness: native no-match
statuses also populate it. Admit only explicit disease-term match classes.
The replay does not claim that every disease was selected by the genotype arm.
"""
import gzip
import hashlib
import json
from pathlib import Path
import pandas as pd
from lirical_cohort import sha, require, accounting

HERE=Path(__file__).resolve().parent
ROOT=HERE.parent
MATCHES={'EXACT_MATCH','EXCLUDED_QUERY_TERM_PRESENT_IN_DISEASE',
    'EXCLUDED_QUERY_TERM_EXCLUDED_IN_DISEASE','QUERY_TERM_PRESENT_BUT_EXCLUDED_IN_DISEASE',
    'QUERY_TERM_SUBCLASS_OF_DISEASE_TERM','DISEASE_TERM_SUBCLASS_OF_QUERY'}


def main():
    native=pd.read_csv(HERE/'lirical/native-phenotype-components.tsv',sep='\t',
        keep_default_na=False,float_precision='round_trip')
    keys=['patient_id','disease_id','query_sign','query_hpo_id']
    require(not native.duplicated(keys).any(),'Duplicate native component')
    index=native.set_index(keys); compared=0; hashes={}
    available_pairs=set(zip(native.patient_id,native.disease_id))
    for path in sorted((ROOT/'lirical-pilot-r1/traces/lirical/attempts').glob('*/receipt.json')):
        receipt=json.loads(path.read_text());identity=receipt['files']['native-output']
        stored=path.parent/identity['stored_path'];raw=gzip.decompress(stored.read_bytes())
        require(sha(stored)==identity['stored_sha256'] and hashlib.sha256(raw).hexdigest()==identity['raw_sha256'],'Saved native output changed')
        data=json.loads(raw);pid=receipt['patient_id'];hashes[pid]=identity['raw_sha256']
        for disease in data['analysisResults']:
            did=disease['diseaseId']
            if (pid,did) not in available_pairs:continue
            for sign,key in [('observed','observedPhenotypicFeatures'),('excluded','excludedPhenotypicFeatures')]:
                for term in disease[key]:
                    row=index.loc[(pid,did,sign,term['query'])]
                    require(row.match_type==term['matchType'] and row.matching_hpo_id==term['match'] and float(row.likelihood_ratio)==term['lr'],'Native component differs from complete run')
                    compared+=1
    require(compared>=123 and len(hashes)==3,'Native parity sample incomplete')
    witnesses=pd.read_csv(HERE/'lirical/recorded-support-witnesses.csv',keep_default_na=False)
    joined=native[native.match_type.isin(MATCHES)].merge(witnesses,
        left_on=['patient_id','disease_id','matching_hpo_id'],right_on=['patient_id','disease_id','hpo_id'],validate='many_to_one')
    joined['likelihood_ratio']=pd.to_numeric(joined.likelihood_ratio)
    joined.to_csv(HERE/'lirical/native-component-source-witnesses.csv',index=False)
    exclusive=joined[joined.exclusive]
    cases=pd.read_csv(HERE/'lirical/cases.csv',keep_default_na=False,float_precision='round_trip').query("audit=='all_causal_gene_diseases'").copy()
    exclusive_patients=set(exclusive.patient_id);any_source_patients=set(joined.patient_id)
    cases['native_component_group']=cases.patient_id.map(lambda p:
        'exclusive_source_term_in_native_component' if p in exclusive_patients else
        'mixed_source_term_in_native_component' if p in any_source_patients else 'no_direct_source_witness')
    rows,draws=accounting(cases,'native_component_group','native_phenotype_component')
    pd.DataFrame(rows).to_csv(HERE/'lirical/component-accounting.csv',index=False)
    # The jars are external inputs to the preserved image. Match each to the
    # retired server's authenticated inventory instead of trusting a version label.
    manifest=ROOT.parent/'server-retirement-20261115/server-evidence-manifest.json'
    entries=json.loads(manifest.read_text())['files']
    known={(Path(x['path']).name,x['sha256']) for x in entries if '/lib/' in x['path']}
    libs=Path('paper/reproducibility/phenotype-signs-2026-11-11/native-fixture/program/lirical-cli-2.4.1/lib')
    jar_hashes={p.name:sha(p) for p in libs.glob('*.jar')}
    require(jar_hashes and all((name,digest) in known for name,digest in jar_hashes.items()),'Native jar differs from retired execution')
    record=dict(status='passed',patients=len(cases),queries=len(native),
        native_components=int(native.match_type.ne('DISEASE_NOT_LOADED').sum()),
        selected_full_native_patients=len(hashes),selected_full_native_components_compared=compared,
        selected_native_disagreements=0,exclusive_witness_rows=len(exclusive),
        exclusive_witness_patients=exclusive.patient_id.nunique(),
        exclusive_favorable_patients=exclusive.loc[exclusive.likelihood_ratio>1,'patient_id'].nunique(),
        exclusive_unfavorable_patients=exclusive.loc[exclusive.likelihood_ratio<1,'patient_id'].nunique(),
        exclusive_non_neutral_patients=exclusive.loc[exclusive.likelihood_ratio!=1,'patient_id'].nunique(),
        native_full_output_hashes=hashes,runtime_jar_hashes=jar_hashes,draws_sha256=draws,
        image_id='sha256:8f747218b2c1cac7e9de5649e41e6d62be2941695805ac4c3cc3468e2987b554',
        code_sha256={p:sha(HERE/p) for p in ['LiricalPhenotypeComponents.java','prepare_lirical_components.py','verify_lirical_components.py']},
        output_sha256=sha(HERE/'lirical/native-phenotype-components.tsv'),
        scope='Exact native phenotype component on frozen signed inputs; whole-patient genotype-aware output use is directly validated for the three retained full traces only. No removal or causal score decomposition.')
    (HERE/'lirical/component-verification.json').write_text(json.dumps(record,indent=2)+'\n')
    print(json.dumps({k:v for k,v in record.items() if 'hash' not in k and k!='code_sha256'},indent=2))


if __name__=='__main__':main()
