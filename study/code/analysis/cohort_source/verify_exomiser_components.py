"""Compare native component replay with human evidence in full native outputs."""
import argparse,gzip,hashlib,json
from pathlib import Path
import pandas as pd
P=Path(__file__).resolve().parent;ROOT=P.parent


def sha(path):
    with path.open('rb') as f:return hashlib.file_digest(f,'sha256').hexdigest()


def main():
    parser=argparse.ArgumentParser();parser.add_argument('--table',default='pilot.tsv');args=parser.parse_args()
    table=P/'exomiser-components'/args.table
    components=pd.read_csv(table,sep='\t',keep_default_na=False,float_precision='round_trip')
    checks=[];compared=0;models=0
    for path in sorted((ROOT/'exomiser-pilot-r2/traces/exomiser/attempts').glob('*/receipt.json')):
        receipt=json.loads(path.read_text());pid=receipt['patient_id'];gene=str(receipt['diagnostics']['expected_gene']['entrez_id'])
        identity=receipt['files']['native-output'];stored=path.parent/identity['stored_path'];raw=gzip.decompress(stored.read_bytes())
        assert sha(stored)==identity['stored_sha256'] and hashlib.sha256(raw).hexdigest()==identity['raw_sha256']
        results=[json.loads(line) for line in raw.splitlines() if str(json.loads(line)['geneIdentifier']['entrezId'])==gene]
        assert len(results)<=1
        for result in results:
            for evidence in result['priorityResults']['HIPHIVE_PRIORITY']['phenotypeEvidence']:
                model=evidence['model']
                if model['organism']!='HUMAN':continue
                disease=model['disease']['diseaseId'];subset=components[(components.patient_id==pid)&(components.disease_id==disease)]
                assert len(subset)>0,(pid,disease)
                assert set(subset.model_score.astype(float))=={evidence['score']},(pid,disease,'model score')
                expected=[]
                for m in evidence['bestPhenotypeMatches']:
                    expected.append((m['query']['id'],m['match']['id'],m['lcs']['id'],m['ic'],m['simj'],m['score']))
                actual=[(r['query'],r['match'],r['lcs'],float(r['ic']),float(r['simj']),float(r['term_score'])) for r in subset.to_dict('records')]
                assert sorted(actual)==sorted(expected),(pid,disease,'term matches')
                compared+=len(expected);models+=1
        checks.append(dict(patient_id=pid,causal_gene_in_full_output=bool(results),native_output_sha256=identity['raw_sha256']))
    record=dict(status='passed',full_output_patients=len(checks),human_models_compared=models,term_components_compared=compared,
        exact_numeric_disagreements=0,checks=checks,component_table_sha256=sha(table),verifier_sha256=sha(Path(__file__)),
        scope='Exact native human-model component parity for the models retained in full output. Component replay alone is not whole-gene ranking or proof of full-output use for other patients.')
    output=P/'exomiser-components'/('pilot-verification.json' if args.table=='pilot.tsv' else 'full-trace-parity.json')
    from verification_output import write_record
    write_record(output,record);print(json.dumps(record,indent=2))


if __name__=='__main__':main()
