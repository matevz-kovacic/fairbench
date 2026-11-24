"""Check corrected signed-input records; do not call them a source proof."""
from collections import Counter
from contextlib import closing
import json
import sqlite3
import tempfile
import zipfile
from pathlib import Path

from .integrity import require, write_csv, write_json

PREFIX = 'results/lirical-signed-unaffected-20261113-workers6/'


def validate_signed(diagnostics, preflight):
    require(diagnostics['input_sha256'] == preflight['vcf_sha256'], 'Changed LIRICAL VCF')
    report = diagnostics['phenotype_input']
    expected, consumed = report['native_expected'], report['native_consumed']
    require(expected['patient_id'] == preflight['patient_id'] and not expected['has_errors'], 'Invalid phenotype expectation')
    require(len(expected['source_observed']) == preflight['observed'] and
            len(expected['source_excluded']) == preflight['absent'], 'Source phenotype counts changed')
    for name in ('observedPhenotypicFeatures', 'excludedPhenotypicFeatures'):
        canonical = lambda values: Counter(json.dumps(v, sort_keys=True) for v in values)
        require(canonical(expected['native_analysis_data'][name]) == canonical(consumed[name]),
                'Native signed phenotype mismatch: ' + name)
        require(canonical(diagnostics['native_inputs'][name]) == canonical(consumed[name]),
                'Native input record differs from audit record')
    require(diagnostics.get('rank_verified') is True, 'Rank verification missing')


def run(root, output):
    with zipfile.ZipFile(root / 'lirical-completed-schedule.zip') as archive, tempfile.TemporaryDirectory() as temp:
        # Extract only the named database to an owned temporary file. Never
        # extract arbitrary paths from a ZIP supplied to the audit.
        require(len(archive.namelist()) == len(set(archive.namelist())), 'Duplicate archive member')
        db = Path(temp) / 'results.sqlite'
        with archive.open(PREFIX + 'results.sqlite') as src, db.open('wb') as dst:
            import shutil
            shutil.copyfileobj(src, dst)
        preflight = json.loads(archive.read(PREFIX + 'signed-batch-preflight.json'))
        patients = {p['patient_id']: p for p in preflight['checks']}
        require(len(patients) == len(preflight['checks']), 'Duplicate preflight patient')
        checks = []
        with closing(sqlite3.connect(db.as_uri() + '?mode=ro', uri=True)) as connection:
            require(connection.execute('PRAGMA integrity_check').fetchall() == [('ok',)], 'Corrupt result database')
            connection.row_factory = sqlite3.Row
            scheduled = {(r['patient_id'], r['dataset_id']) for r in connection.execute('SELECT * FROM schedule')}
            observed = set()
            for result in connection.execute('SELECT * FROM results ORDER BY patient_id,dataset_index'):
                key = (result['patient_id'], result['dataset_id'])
                require(key in scheduled and key not in observed, 'Unscheduled or duplicate result')
                observed.add(key)
                diagnostics = json.loads(result['diagnostics'])
                valid = result['outcome'] in ('ranked', 'not_ranked')
                if valid:
                    validate_signed(diagnostics, patients[result['patient_id']])
                else:
                    require(result['outcome'] == 'failed', 'Unknown execution outcome')
                    require(result['top1_credit'] is None, 'Failed cell was assigned a score')
                checks.append(dict(patient_id=key[0], dataset_id=key[1], outcome=result['outcome'],
                    signed_input_verified=valid, output_sha256=diagnostics.get('output_sha256', ''),
                    detailed_native_output_retained=False))
    write_csv(output / 'lirical-signed-record-checks.csv', checks)
    counts = dict(Counter(r['outcome'] for r in checks))
    report = dict(status='saved_signed_records_verified', patients=len(patients), scheduled_cells=len(scheduled),
        recorded_cells=len(checks), unrecorded_cells=len(scheduled - observed), outcomes=counts,
        signed_cells_verified=sum(r['signed_input_verified'] for r in checks),
        source_mechanism_status='unresolved',
        reason='Saved ranks and signed-input diagnostics lack full per-disease likelihood records. Hashes alone cannot reconstruct those records.',
        next_step='Use the opt-in isolated trace replay to retain native JSON and exact HPOA before temporary cleanup.',
        final_manuscript_estimates=False, new_native_runs=0)
    write_json(output / 'lirical-verification.json', report)
    return report
