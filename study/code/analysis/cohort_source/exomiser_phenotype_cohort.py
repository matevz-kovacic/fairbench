"""Audit authentic Exomiser human profiles against its declared HPO source.

The H2 profile drops citations. Rejoin only exact disease/term pairs to the
officially named HPOA release; unmapped pairs remain unresolved. Do not infer
the provenance of mouse, fish, network, variant or other scoring inputs.
"""
import csv,gzip,hashlib,json
from collections import defaultdict
from pathlib import Path
import pandas as pd
from lirical_cohort import reference_set,sha,require,accounting
HERE=Path(__file__).resolve().parent
ROOT=HERE.parent
PROFILE=HERE/'all-snapshots/2602-native-human-profiles.tsv'


def inputs():
    identity=json.loads((HERE/'phenotype-acquisition-status.json').read_text())
    require(identity['status']=='verified' and identity['member_sha256']=='8d758ed0cb4ddd73d6144ec3612dc356e3590b0477f97be53a86916d5f4e16d2','Unverified native database')
    expected={line.split()[1]:line.split()[0] for line in (HERE/'phenotype-export-sha256.txt').read_text().splitlines()}
    require(sha(HERE/'disease_profiles.tsv')==expected['disease_profiles.tsv'],'Native export changed')
    native_receipt=json.loads((HERE/'all-snapshots/2602-native-verification.json').read_text())
    require(native_receipt['status']=='verified' and sha(PROFILE)==native_receipt['outputs']['native-human-profiles.tsv'],
        'Native consumer model export changed')
    source=HERE/'inputs/exomiser-sources/phenotype-2026-01-08.hpoa'
    require(sha(source)=='506d358590b0f0367cd09332bba73a95cd753cd281a9ecaee00a655ced82e422','Declared HPO source changed')
    sources=defaultdict(set);aspects=defaultdict(set)
    for row in csv.DictReader((line for line in source.open(encoding='utf-8-sig') if not line.startswith('#')),delimiter='\t'):
        if row['qualifier']:continue
        key=(row['database_id'],row['hpo_id']);aspects[key].add(row['aspect'])
        if row['aspect']=='P':sources[key].update(reference_set(row['reference']))
    profiles=defaultdict(set)
    for row in csv.DictReader(PROFILE.open(encoding='utf-8'),delimiter='\t'):
        for term in row['HP_ID'].split(','):
            if term not in ('','\\N'):profiles[row['GENE_ID']].add((row['DISEASE_ID'],term))
    return identity,source,sources,aspects,profiles


def main():
    out=HERE/'exomiser-phenotype';out.mkdir(exist_ok=True)
    identity,source,sources,aspects,profiles=inputs()
    pairs=pd.read_csv(ROOT/'corrected-analysis/exomiser/pairs.csv',keep_default_na=False,float_precision='round_trip')
    require(len(pairs)==5886 and pairs.patient_id.nunique()==5886,'Corrected cohort changed')
    cases=[];witnesses=[]
    for p in pairs.to_dict('records'):
        latest=json.loads(p['diagnostics_latest']);prior=json.loads(p['diagnostics_baseline'])
        require(latest['input_sha256']==prior['input_sha256'],'Paired input changed')
        require(p['outcome_latest'] in ['ranked','not_ranked'] and p['outcome_baseline'] in ['ranked','not_ranked'],'Failed outcome must not be zero')
        gene=str(latest['expected_gene']['entrez_id']);publication=p['publication_cluster'];profile=profiles[gene]
        own=[key for key in profile if sources.get(key)=={publication}]
        mixed=[key for key in profile if publication in sources.get(key,set()) and key not in own]
        unknown=[key for key in profile if key not in sources and not (aspects.get(key,set()) & {'I','C'})]
        group=('exclusive_recorded_support_present' if own else 'mixed_recorded_support_only' if mixed else
            'no_own_support_traced' if profile else 'no_human_profile')
        cases.append(dict(patient_id=p['patient_id'],publication=publication,gene_id=gene,
            gene=latest['expected_gene']['symbol'],support_group=group,native_profile_pairs=len(profile),
            matched_source_phenotype_pairs=sum(key in sources for key in profile),
            unresolved_pairs=len(unknown),exclusive_source_pairs=len(own),mixed_source_pairs=len(mixed),
            baseline_top1=p['top1_credit_baseline'],final_top1=p['top1_credit_latest'],
            baseline_outcome=p['outcome_baseline'],final_outcome=p['outcome_latest'],input_sha256=latest['input_sha256']))
        for disease,term in sorted(own+mixed):
            witnesses.append(dict(patient_id=p['patient_id'],publication=publication,gene_id=gene,
                disease_id=disease,hpo_id=term,recorded_support=';'.join(sorted(sources[disease,term])),
                exclusive=(sources[disease,term]=={publication})))
    frame=pd.DataFrame(cases);frame.to_csv(out/'cases.csv',index=False)
    pd.DataFrame(witnesses).to_csv(out/'source-witnesses.csv',index=False)
    summary,draw_hash=accounting(frame,'support_group','native_human_profiles_declared_HPO_source')
    pd.DataFrame(summary).to_csv(out/'summary.csv',index=False)
    native=[];trace_checks=[]
    for path in sorted((ROOT/'exomiser-pilot-r2/traces/exomiser/attempts').glob('*/receipt.json')):
        receipt=json.loads(path.read_text());pid=receipt['patient_id'];pub=frame.set_index('patient_id').loc[pid,'publication']
        gene=str(receipt['diagnostics']['expected_gene']['entrez_id']);f=receipt['files']['native-output']
        stored=path.parent/f['stored_path'];raw=gzip.decompress(stored.read_bytes())
        require(sha(stored)==f['stored_sha256'] and hashlib.sha256(raw).hexdigest()==f['raw_sha256'],'Native trace changed')
        matches=[json.loads(line) for line in raw.splitlines() if str(json.loads(line)['geneIdentifier']['entrezId'])==gene]
        require(len(matches)<=1,'Ambiguous causal gene')
        trace_checks.append(dict(patient_id=pid,causal_gene_returned=bool(matches),native_output_sha256=f['raw_sha256']))
        for result in matches:
            priority=result['priorityResults']['HIPHIVE_PRIORITY']
            for evidence in priority['phenotypeEvidence']:
                model=evidence['model']
                if model['organism']!='HUMAN':continue
                disease=model['disease']['diseaseId']
                require(all((disease,t) in profiles[gene] for t in model['disease']['phenotypeIds']),'Native model differs from authenticated DB export')
                for match in evidence['bestPhenotypeMatches']:
                    key=(disease,match['match']['id']);support=sources.get(key,set())
                    if pub not in support:continue
                    native.append(dict(patient_id=pid,gene_id=gene,disease_id=disease,
                        query_hpo_id=match['query']['id'],matched_hpo_id=key[1],
                        recorded_support=';'.join(sorted(support)),exclusive=(support=={pub}),
                        native_match_score=match['score'],native_similarity=match['simj'],
                        native_human_model_score=evidence['score'],native_gene_priority_score=result['priorityScore'],
                        native_output_sha256=f['raw_sha256']))
    pd.DataFrame(native).to_csv(out/'selected-native-phenotype-witnesses.csv',index=False)
    report=dict(status='completed',patients=len(pairs),publications=pairs.publication_cluster.nunique(),
        native_database_sha256=identity['member_sha256'],native_profile_export_sha256=sha(PROFILE),
        declared_HPOA_sha256=sha(source),source_declaration='https://github.com/exomiser/Exomiser/discussions/640',
        source_version='2026-01-08',pair_sha256=sha(ROOT/'corrected-analysis/exomiser/pairs.csv'),
        code_sha256=sha(Path(__file__)),draws_sha256=draw_hash,trace_checks=trace_checks,
        selected_native_witnesses=len(native),selected_native_witness_patients=len({x['patient_id'] for x in native}),
        scope='Exact human disease/phenotype pairs in the consumed database, joined to the HPOA release explicitly named by its provider. The native DB omits citations; unresolved mappings and other knowledge routes are not assigned independent provenance. No removal or causal decomposition.')
    (out/'verification.json').write_text(json.dumps(report,indent=2)+'\n')
    print(pd.DataFrame(summary)[['category','patients','baseline_pct','final_pct','temporal_contribution_pp','temporal_ci_low','temporal_ci_high']].to_string(index=False))
    print('Selected native phenotype witnesses',len(native),'patients',report['selected_native_witness_patients'])


if __name__=='__main__':main()
