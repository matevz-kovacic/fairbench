"""Connect recorded publication support to terms in native LIRICAL scoring.

Run after the accepted fresh-run audit. This adds term-level evidence; it does
not estimate a removal effect or infer a cause for the whole temporal gain.
"""
import csv
import gzip
import hashlib
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parent


def digest(path):
    with path.open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def main(output_root=ROOT):
    out = output_root / 'lirical-proof-from-primary'
    audit = json.loads((out / 'fresh-run-audit.json').read_text())
    if audit['trace_replays_verified'] != 3:
        raise ValueError('Three primary-matched native traces are required')
    with (out / 'lirical-native-source-witnesses.csv').open(newline='') as stream:
        support = list(csv.DictReader(stream))
    rows, patients = [], []
    for receipt_path in sorted((ROOT / 'lirical-pilot-r1/traces/lirical/attempts').glob('*/receipt.json')):
        receipt = json.loads(receipt_path.read_text())
        identity = receipt['files']['native-output']
        payload = gzip.decompress((receipt_path.parent / identity['stored_path']).read_bytes())
        if hashlib.sha256(payload).hexdigest() != identity['raw_sha256']:
            raise ValueError('Native output hash changed')
        native = json.loads(payload)
        diseases = {d['diseaseId']: d for d in native['analysisResults']}
        own = [r for r in support if r['patient_id'] == receipt['patient_id']
               and r['exclusive_own_publication'] == 'True']
        start = len(rows)
        for record in own:
            disease = diseases[record['disease_id']]
            for key, sign in [('observedPhenotypicFeatures', 'observed'),
                              ('excludedPhenotypicFeatures', 'excluded')]:
                for feature in disease[key]:
                    # Demand an explicit native term match. An annotation merely
                    # existing in the file does not prove this scoring path used it.
                    if feature['match'] != record['hpo_id']:
                        continue
                    if feature['matchType'] in ('NO_MATCH_BELOW_ROOT', 'EXCLUDED_QUERY_TERM_NOT_PRESENT'):
                        continue
                    rows.append(dict(patient_id=receipt['patient_id'],
                        dataset_id=receipt['dataset_id'], publication=record['publication'],
                        disease_id=record['disease_id'], gene_id=record['gene_id'],
                        annotation_hpo_id=record['hpo_id'], query_hpo_id=feature['query'],
                        query_sign=sign, match_type=feature['matchType'],
                        native_likelihood_ratio=feature['lr'],
                        native_disease_posterior=disease['posttestProbability'],
                        native_explanation=feature['explanation'],
                        native_output_sha256=identity['raw_sha256'],
                        trace_receipt_sha256=digest(receipt_path)))
        matched = rows[start:]
        if not matched:
            raise ValueError('No native scoring witness for ' + receipt['patient_id'])
        patients.append(dict(patient_id=receipt['patient_id'],
            own_publication_assertions=len(own), scoring_witnesses=len(matched),
            observed_scoring_witnesses=sum(r['query_sign'] == 'observed' for r in matched),
            excluded_scoring_witnesses=sum(r['query_sign'] == 'excluded' for r in matched)))
    with (out / 'lirical-native-term-witnesses.csv').open('w', newline='', encoding='utf-8') as stream:
        writer = csv.DictWriter(stream, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)
    report = dict(status='verified_for_three_selected_replays', patients=patients,
        primary_comparison_audit_sha256=digest(out / 'fresh-run-audit.json'),
        witness_csv_sha256=digest(out / 'lirical-native-term-witnesses.csv'),
        scope='Authentic consumed annotations cite the evaluated publication exclusively; native output records linked phenotype scoring terms. Individual annotation effects and whole-cohort causal attribution are not estimated.',
        selection='Targeted illustrative patients, not a prevalence sample; not among the previously held date cases, without claiming an exhaustive first-publication audit.')
    (out / 'lirical-native-term-witnesses.json').write_text(
        json.dumps(report, indent=2)+'\n', encoding='utf-8', newline='\n')
    print(json.dumps(report, indent=2))


if __name__ == '__main__':
    main()
