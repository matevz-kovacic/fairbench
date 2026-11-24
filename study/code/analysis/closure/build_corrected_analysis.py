"""Assemble corrected temporal comparisons without rewriting frozen runs.

Every source is preserved. Replacement runs supersede whole patient schedules,
not selected favorable cells. Failed native outcomes are never credited as zero.
The dated-source decisions were prepared before these replacement runs.
"""
import argparse
import importlib.util
import json
from pathlib import Path
import sqlite3
import sys
import zipfile

import numpy as np
import pandas as pd

HERE = Path(__file__).resolve().parent
PROJECT = HERE.parents[2]
sys.path.insert(0, str(PROJECT / 'scripts'))
from followup_common import sha, verify_bundle, save

spec = importlib.util.spec_from_file_location('original_statistics', PROJECT / 'paper/results-work/analyze.py')
statistics = importlib.util.module_from_spec(spec)
spec.loader.exec_module(statistics)


def require(value, message):
    if not value:
        raise ValueError(message)


def read_database(path):
    with sqlite3.connect(path.resolve().as_uri()+'?mode=ro', uri=True) as db:
        require(db.execute('PRAGMA integrity_check').fetchone() == ('ok',), 'SQLite integrity failure')
        frame = pd.read_sql_query('SELECT * FROM results', db)
        schedule = pd.read_sql_query('SELECT patient_id,dataset_id FROM schedule', db)
    require(not frame.duplicated(['patient_id', 'dataset_id']).any(), 'Repeated result cell')
    require(set(map(tuple, schedule.values)) == set(map(tuple, frame[['patient_id', 'dataset_id']].values)),
            'Incomplete or unexpected result schedule')
    for k in [1, 3, 10]:
        values = []
        for row in frame.itertuples():
            if row.outcome == 'failed':
                require(pd.isna(getattr(row, f'top{k}_credit')), 'Failed outcome has numerical credit')
                values.append(np.nan)
            elif row.outcome == 'not_ranked':
                require(getattr(row, f'top{k}_credit') == 0, 'Absent gene has nonzero credit')
                values.append(0.)
            elif row.outcome == 'ranked':
                require(row.tied_score_count > 0 and row.higher_score_count >= 0, 'Invalid rank counts')
                credit = max(0., min(1., (k-row.higher_score_count)/row.tied_score_count))
                require(abs(credit-getattr(row, f'top{k}_credit')) <= 1e-15, 'Rank/credit mismatch')
                values.append(credit)
            else:
                raise ValueError('Unknown outcome')
        frame[f'top{k}_credit'] = values
    return frame


def extract_correction(system):
    parallel = HERE/'exomiser-parallel/exomiser-date-corrections-parallel.zip'
    if system == 'exomiser' and parallel.exists():
        manifest = verify_bundle(parallel)
        require(manifest['context'].get('kind') == 'derived_union_of_native_scopes'
                and manifest['context'].get('accepted_full_schedule') is True,
                'Parallel correction lacks explicit complete-union provenance')
        directory = HERE/'exomiser-parallel/received'
        with zipfile.ZipFile(parallel) as z:
            for row in manifest['files']:
                path = directory/row['path']
                if path.exists():
                    require(sha(path) == row['sha256'], 'Extracted parallel source changed')
                else:
                    z.extract(row['path'], directory)
        # Independently re-check the native source scopes after transfer. The
        # union is derived data; no frozen native run is relabelled complete.
        spec = importlib.util.spec_from_file_location('parallel_native_validation', HERE/'exomiser-parallel/assemble.py')
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        plan, records, metadata, datasets, evidence, columns = module.validate(directory)
        database = directory/'assembled/results.sqlite'
        report = json.loads((directory/'assembled/verification.json').read_text())
        require(sha(database) == report['database_sha256'], 'Derived database identity differs')
        with sqlite3.connect(database.resolve().as_uri()+'?mode=ro',uri=True) as db:
            db.row_factory = sqlite3.Row
            actual = {module.key(dict(r)):dict(r) for r in db.execute('SELECT * FROM results')}
        require(actual == records, 'Derived rows differ from native sources')
        require(json.loads(database.with_name('patient_metadata.json').read_text()) == [metadata[k] for k in sorted(metadata)],
                'Derived patient metadata differs from native sources')
        return database, sha(parallel)
    archive = HERE / f'{system}-date-corrections-r2.zip'
    manifest = verify_bundle(archive)
    require(manifest['context']['exit_code'] == 0, 'Correction process did not complete successfully')
    directory = HERE / f'{system}-date-corrections-r2'
    with zipfile.ZipFile(archive) as z:
        for row in manifest['files']:
            path = directory / row['path']
            if path.exists():
                require(sha(path) == row['sha256'], 'Extracted correction was changed')
            else:
                z.extract(row['path'], directory)
    candidates = list((directory/'results').glob('*/results.sqlite'))
    require(len(candidates) == 1, 'Ambiguous correction database')
    return candidates[0], sha(archive)


def assemble(system):
    original = PROJECT / 'results/server-2026-11-06/results' / system / '2026-10-23'
    old_path = original / 'results.sqlite'
    original_inventory = json.loads((PROJECT/'results/server-2026-11-06/bundle-inventory.json').read_text())
    indexed = {r['path']: r for r in original_inventory['files']}
    for name in ['results.sqlite', 'patient_metadata.json']:
        key = f'results/{system}/2026-10-23/{name}'
        require(sha(original/name) == indexed[key]['sha256'], 'Original archive identity changed')
    old = read_database(old_path)
    metadata = {r['patient_id']: r for r in json.loads((original/'patient_metadata.json').read_text())}
    # The signed LIRICAL run supersedes every unsigned cell, even where a score
    # happens to agree. Date-held patients are admitted only through new runs.
    if system == 'lirical':
        base_path = HERE/'signed-primary/results.sqlite'
        require(sha(base_path) == 'd62108c0138fa1f340450561e20ba3756fd032fb246a5e5c7670415e91461e75',
                'Signed primary identity changed')
        base = read_database(base_path)
        expected_failed = 'PMID_40081376_Individual_25'
        failures = base[base.outcome.eq('failed')]
        require(len(failures) == 6 and set(failures.patient_id) == {expected_failed},
                'Unexpected signed-input failure')
    else:
        base_path, base = old_path, old.copy()
        expected_failed = None
        require(not base.outcome.eq('failed').any(), 'Unexpected original failure')
    decisions = json.loads((HERE/'date-adjudications.json').read_text())
    selected = [r for r in decisions['system_decisions'] if r['system'] == system]
    correction_path, correction_zip_sha = extract_correction(system)
    replacement = read_database(correction_path)
    require(not replacement.outcome.eq('failed').any(), 'Failed replacement cell')
    replace_meta = {r['patient_id']: r for r in json.loads(correction_path.with_name('patient_metadata.json').read_text())}
    corrected_ids = {r['patient_id'] for r in decisions['decisions'] if r['corrected_date']}
    expected = {r['patient_id'] for r in selected if r['patient_id'] in corrected_ids and
                r['earliest_baseline'] is not None}
    require(set(replacement.patient_id) == expected, 'Replacement patient scope differs from date decisions')
    # Repeat cells certify that changing the cutoff did not change scoring.
    common = old.merge(replacement, on=['patient_id', 'dataset_id'], suffixes=('_old', '_new'))
    for column in ['outcome', 'correct_gene_rank', 'candidate_count', 'higher_score_count',
                   'tied_score_count', 'top1_credit', 'top3_credit', 'top10_credit']:
        left, right = common[column+'_old'], common[column+'_new']
        if system != 'lirical':
            require(((left == right) | (left.isna() & right.isna())).all(),
                    'Replayed overlap differs: '+column)
    excluded = {r['patient_id']: r['definitive_inclusion'] for r in selected
                if r['definitive_inclusion'].startswith('exclude')}
    if expected_failed:
        excluded[expected_failed] = 'exclude_signed_input_conflict_at_baseline'
    base = base[~base.patient_id.isin(corrected_ids | set(excluded))]
    replacement = replacement[~replacement.patient_id.isin(excluded)]
    combined = pd.concat([base, replacement], ignore_index=True)
    require(not combined.outcome.eq('failed').any(), 'Failed cell reached definitive analysis')
    require(not combined.duplicated(['patient_id', 'dataset_id']).any(), 'Merged result duplicated')
    metadata.update(replace_meta)
    metadata = {p: metadata[p] for p in sorted(set(combined.patient_id))}
    before = combined[combined.dataset_index.eq(0)].copy()
    require(before.patient_id.is_unique and set(before.patient_id) == set(combined.patient_id), 'Invalid baseline membership')
    final_date = combined.dataset_date.max()
    final = combined[combined.dataset_date.eq(final_date)].copy()
    require(final.patient_id.is_unique and set(final.patient_id) == set(before.patient_id), 'Unmatched final cohort')
    for row in before.itertuples():
        require(row.dataset_date < metadata[row.patient_id]['publication']['lower'], 'Baseline violates strict cutoff')
    for decision in selected:
        if decision['patient_id'] in expected:
            baseline = before[before.patient_id.eq(decision['patient_id'])].iloc[0]
            require(baseline.dataset_id == decision['earliest_baseline'], 'Incorrect corrected baseline')
    before['publication_cluster'] = before.patient_id.map(lambda p: statistics.cluster_label(metadata[p]['publication']))
    pairs = before.merge(final, on='patient_id', suffixes=('_baseline', '_latest'), validate='one_to_one')
    pairs['novelty_stratum'] = pairs.novelty_stratum_baseline
    pairs['novelty_basis'] = pairs.novelty_basis_baseline
    pairs['baseline_age_days'] = pairs.apply(lambda r:
        (pd.Timestamp(metadata[r.patient_id]['publication']['lower'])-pd.Timestamp(r.dataset_date_baseline)).days, axis=1)
    pairs['later_lag_days'] = pairs.apply(lambda r:
        (pd.Timestamp(r.dataset_date_latest)-pd.Timestamp(metadata[r.patient_id]['publication']['upper'])).days, axis=1)
    require(pairs.later_lag_days.gt(0).all(), 'Final release does not follow patient publication')
    out = HERE/'corrected-analysis'/system
    out.mkdir(parents=True, exist_ok=True)
    # Default Python float formatting retains round-trip precision.
    combined.sort_values(['patient_id', 'dataset_index']).to_csv(out/'records.csv', index=False)
    pairs.sort_values('patient_id').to_csv(out/'pairs.csv', index=False)
    save(out/'patient_metadata.json', list(metadata.values()))
    pd.DataFrame([dict(patient_id=p, reason=r) for p, r in sorted(excluded.items())]).to_csv(out/'correction-exclusions.csv', index=False)
    summaries = statistics.summarize_pairs(pairs, system, 'system_eligible')
    pd.DataFrame(summaries).to_csv(out/'estimates.csv', index=False)
    report = dict(system=system, status='corrected_temporal_pairs_verified',
        original_patients=int(old.patient_id.nunique()), definitive_patients=len(pairs),
        publications=int(pairs.publication_cluster.nunique()), replacement_patients=int(replacement.patient_id.nunique()),
        replacement_cells=len(replacement), overlap_cells=len(common),
        overlap_scores_compared=(system != 'lirical'),
        overlap_note='Unsigned versus signed LIRICAL scores are not expected to match' if system == 'lirical' else 'All overlapping rank/count/credit fields match exactly',
        corrected_cells=len(combined), failed_cells_in_definitive_analysis=0,
        original_database_sha256=sha(old_path), primary_database_sha256=sha(base_path),
        correction_archive_sha256=correction_zip_sha, date_decisions_sha256=sha(HERE/'date-adjudications.json'),
        statistics_code_sha256=sha(PROJECT/'paper/results-work/analyze.py'),
        exclusions=excluded, final_release=final_date,
        analysis_scope='Post-review, source-adjudicated temporal comparison; no annotation-removal intervention')
    save(out/'verification.json', report)
    print(json.dumps({k: report[k] for k in ['system', 'definitive_patients', 'replacement_cells', 'overlap_cells', 'status']}))
    print(pd.DataFrame(summaries)[['top_k','baseline_percent','later_percent','difference_pp','ci_low_pp','ci_high_pp']].to_string(index=False))


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('system', choices=['phrank','phen2disease','lirical','exomiser'])
    assemble(parser.parse_args().system)
