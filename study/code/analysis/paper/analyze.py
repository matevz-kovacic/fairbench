"""Derive manuscript tables from the immutable completed server bundle.

Run from any directory. This reads the experiments; it never modifies them.
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
import platform

import numpy as np
import pandas as pd

HERE = Path(__file__).resolve().parent
PROJECT = HERE.parents[1]
BUNDLE = PROJECT / 'results/server-2026-11-06'
ROOT = BUNDLE / 'results'
TABLES = HERE / 'source-data'
SYSTEMS = ['exomiser', 'lirical', 'phrank', 'phen2disease']
LABELS = dict(zip(SYSTEMS, ['Exomiser', 'LIRICAL', 'Phrank', 'Phen2Disease']))
KS = [1, 3, 10]
DRAWS = 10000
SEED = 20261109
INPUTS = {}
INVENTORY = {r['path']: r for r in json.loads((BUNDLE / 'bundle-inventory.json').read_text())['files']}


def digest(path):
    with path.open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def verified(path):
    key = path.relative_to(BUNDLE).as_posix()
    record = INVENTORY[key]
    if key not in INPUTS:
        assert path.stat().st_size == record['bytes']
        assert digest(path) == record['sha256'], key
        INPUTS[key] = record
    return path


def read_json(path):
    return json.loads(verified(path).read_text(encoding='utf-8'))


def read_csv(path, **kwargs):
    return pd.read_csv(verified(path), **kwargs)


def save(name, frame):
    frame.to_csv(TABLES / (name + '.csv'), index=False, float_format='%.12g')


def cluster_label(publication):
    if publication.get('pmid'):
        return 'PMID:' + str(publication['pmid'])
    if publication.get('doi'):
        return 'DOI:' + publication['doi'].lower()
    raise ValueError('Missing publication identifier')


def interval(values, clusters, label):
    """Paired patient-weighted mean; resample whole source publications."""
    values = np.asarray(values, dtype=float)
    if values.ndim == 1:
        values = values[:, None]
    codes, keys = pd.factorize(np.asarray(clusters), sort=True)
    assert len(keys) > 1 and np.all(codes >= 0)
    sizes = np.bincount(codes)
    totals = np.zeros((len(keys), values.shape[1]))
    np.add.at(totals, codes, values)
    random = np.random.Generator(np.random.PCG64(
        SEED + int.from_bytes(hashlib.sha256(label.encode()).digest()[:8], 'big')))
    estimates = []
    for start in range(0, DRAWS, 100):
        draw = random.integers(len(keys), size=(min(100, DRAWS - start), len(keys)))
        estimates.append(totals[draw].sum(axis=1) / sizes[draw].sum(axis=1)[:, None] * 100)
    low, high = np.quantile(np.concatenate(estimates), [.025, .975], axis=0, method='linear')
    return low, high, len(keys)


def summarize_pairs(pairs, system, subset, stratum='all', evidence='all'):
    changes = np.column_stack([pairs[f'top{k}_credit_latest'] - pairs[f'top{k}_credit_baseline'] for k in KS])
    seed_label = system + '\n' + '\n'.join(sorted(pairs.patient_id))
    low, high, publications = interval(changes, pairs['publication_cluster'], seed_label)
    rows = []
    for i, k in enumerate(KS):
        before = pairs[f'top{k}_credit_baseline'].to_numpy()
        after = pairs[f'top{k}_credit_latest'].to_numpy()
        change = after - before
        rows.append(dict(system=system, subset=subset, stratum=stratum, evidence=evidence,
                         top_k=k, n=len(pairs), publications=publications,
                         baseline_percent=100 * before.mean(), later_percent=100 * after.mean(),
                         difference_pp=100 * change.mean(), ci_low_pp=low[i], ci_high_pp=high[i],
                         increased_credit=int((change > 1e-12).sum()),
                         decreased_credit=int((change < -1e-12).sum()),
                         unchanged_credit=int((abs(change) <= 1e-12).sum())))
    return rows


def main_tables():
    frames, pairs, metadata, flow, exclusions, evidence, audit = {}, {}, {}, [], [], [], {}
    trajectories, fixed_trajectories = [], []
    for system in SYSTEMS:
        directory = ROOT / system / '2026-10-23'
        manifest = read_json(directory / 'manifest.json')
        assert manifest['status'] == 'complete' and manifest['failed_cells'] == manifest['pending_cells'] == 0
        frame = read_csv(directory / 'records.csv')
        assert len(frame) == manifest['recorded_cells']
        assert not frame.duplicated(['patient_id', 'dataset_id']).any()
        assert set(frame.outcome) <= {'ranked', 'not_ranked'}
        for k in KS:
            calculated = np.where(frame.outcome.eq('not_ranked'), 0.,
                                  np.clip((k - frame.higher_score_count) / frame.tied_score_count, 0, 1))
            assert np.allclose(calculated, frame[f'top{k}_credit'], atol=1e-12, rtol=0)
        baseline = frame[frame.dataset_index.eq(0)].copy()
        assert baseline.patient_id.is_unique
        meta = {r['patient_id']: r for r in read_json(directory / 'patient_metadata.json')}
        baseline['publication_cluster'] = baseline.patient_id.map(lambda p: cluster_label(meta[p]['publication']))
        for row in baseline.itertuples():
            assert row.dataset_date < meta[row.patient_id]['publication']['lower']
        latest_date = frame.dataset_date.max()
        latest = frame[frame.dataset_date.eq(latest_date)]
        assert latest.patient_id.is_unique and set(baseline.patient_id) == set(latest.patient_id)
        pair = baseline.merge(latest, on='patient_id', suffixes=('_baseline', '_latest'), validate='one_to_one')
        for column in ['novelty_stratum', 'novelty_basis', 'novelty_evidence_id', 'patient_publication_date']:
            assert (pair[column + '_baseline'] == pair[column + '_latest']).all()
        assert pair.dataset_index_latest.gt(0).all()
        pair['novelty_stratum'] = pair.novelty_stratum_baseline
        pair['novelty_basis'] = pair.novelty_basis_baseline
        pair['baseline_age_days'] = pair.apply(
            lambda r: (pd.Timestamp(meta[r.patient_id]['publication']['lower']) - pd.Timestamp(r.dataset_date_baseline)).days, axis=1)
        pair['later_lag_days'] = pair.apply(
            lambda r: (pd.Timestamp(r.dataset_date_latest) - pd.Timestamp(meta[r.patient_id]['publication']['upper'])).days, axis=1)
        assert pair.later_lag_days.gt(0).all()
        frames[system], pairs[system], metadata[system] = frame, pair, meta
        excluded = read_csv(directory / 'exclusions.csv')
        assert excluded.patient_id.is_unique and not set(excluded.patient_id) & set(baseline.patient_id)
        assert len(baseline) + len(excluded) == 10377
        for reason, group in excluded.groupby('reason'):
            exclusions.append(dict(system=system, reason=reason, cases=len(group)))
        for (stratum, basis), group in baseline.groupby(['novelty_stratum', 'novelty_basis']):
            evidence.append(dict(system=system, stratum=stratum, evidence=basis, cases=len(group)))
        flow.append(dict(system=system, source_cases=10377, eligible_cases=len(baseline), excluded_cases=len(excluded),
                         publications=baseline.publication_cluster.nunique(), evaluations=len(frame),
                         snapshots=frame.dataset_id.nunique(), earliest_snapshot=frame.dataset_date.min(),
                         latest_snapshot=latest_date, baseline_age_median_days=pair.baseline_age_days.median(),
                         baseline_age_max_days=pair.baseline_age_days.max(), latest_lag_median_days=pair.later_lag_days.median(),
                         baseline_not_ranked=int(baseline.outcome.eq('not_ranked').sum()),
                         latest_not_ranked=int(latest.outcome.eq('not_ranked').sum())))
        accuracy = read_csv(directory / 'accuracy.csv')
        primary = accuracy[accuracy.tie_policy.eq('fractional')].copy()
        assert primary[['later_failed_cases', 'baseline_failed_cases', 'baseline_missing_cases']].eq(0).all().all()
        for row in primary.itertuples():
            later = frame[frame.dataset_id.eq(row.dataset_id) & frame.dataset_index.gt(0)]
            if row.novelty_stratum != 'all':
                later = later[later.novelty_stratum.eq(row.novelty_stratum)]
            b = baseline.set_index('patient_id').loc[later.patient_id]
            assert len(later) == row.paired_cases
            assert abs(later[f'top{row.top_k}_credit'].mean() * 100 - row.later_accuracy_percent) < 1e-9
            assert abs(b[f'top{row.top_k}_credit'].mean() * 100 - row.baseline_accuracy_percent) < 1e-9
        primary.insert(0, 'system', system)
        trajectories.append(primary)
        first_later = frame.loc[frame.dataset_index.gt(0), 'dataset_date'].min()
        fixed_ids = set(frame.loc[frame.dataset_date.eq(first_later) & frame.dataset_index.gt(0), 'patient_id'])
        fixed_baseline = baseline[baseline.patient_id.isin(fixed_ids)]
        assert fixed_baseline.dataset_date.nunique() == 1
        fixed = frame[frame.patient_id.isin(fixed_ids)]
        for date, group in fixed.groupby('dataset_date'):
            assert set(group.patient_id) == fixed_ids
            for k in KS:
                before = fixed_baseline[f'top{k}_credit'].mean() * 100
                after = group[f'top{k}_credit'].mean() * 100
                fixed_trajectories.append(dict(system=system, dataset_date=date, top_k=k, n=len(fixed_ids),
                                               baseline_percent=before, later_percent=after, difference_pp=after-before))
        ordered = frame.sort_values(['patient_id', 'dataset_index'])
        transitions = ordered.groupby('patient_id').top1_credit.diff().dropna()
        audit[system] = dict(adjacent_transitions=len(transitions), top1_increases=int((transitions > 1e-12).sum()),
                             top1_decreases=int((transitions < -1e-12).sum()),
                             top1_unchanged=int((abs(transitions) <= 1e-12).sum()))
    common = set.intersection(*(set(p.patient_id) for p in pairs.values()))
    assert common
    summary = []
    for system, pair in pairs.items():
        summary += summarize_pairs(pair, system, 'all_eligible')
        summary += summarize_pairs(pair[pair.patient_id.isin(common)], system, 'shared_eligible')
        for stratum, group in pair.groupby('novelty_stratum'):
            summary += summarize_pairs(group, system, 'all_eligible', stratum)
            curated = group[group.novelty_basis.eq('curated_evidence')]
            if len(curated) and curated.publication_cluster.nunique() > 1:
                summary += summarize_pairs(curated, system, 'all_eligible', stratum, 'curated_evidence')
        export = pair[['patient_id', 'publication_cluster', 'novelty_stratum', 'novelty_basis',
                       'dataset_id_baseline', 'dataset_date_baseline', 'dataset_id_latest', 'dataset_date_latest',
                       'baseline_age_days', 'later_lag_days'] + [f'top{k}_credit_{arm}' for k in KS for arm in ['baseline', 'latest']]].copy()
        export['shared_eligible'] = export.patient_id.isin(common)
        save('paired-main-' + system, export)
    save('main-summary', pd.DataFrame(summary))
    save('main-cohort-flow', pd.DataFrame(flow))
    save('main-exclusions', pd.DataFrame(exclusions))
    save('main-stratum-evidence', pd.DataFrame(evidence))
    save('main-trajectories', pd.concat(trajectories, ignore_index=True))
    save('main-fixed-cohort-trajectories', pd.DataFrame(fixed_trajectories))
    save('main-transitions', pd.DataFrame([dict(system=k, **v) for k, v in audit.items()]))
    return dict(shared_eligible_cases=len(common), unique_eligible_cases=len(set.union(*(set(p.patient_id) for p in pairs.values()))),
                completed_evaluations=sum(len(f) for f in frames.values()))


def reassessments():
    rows, fidelities, flows = [], {}, []
    directory = ROOT / 'original_benchmarks/exomiser/pheval_2025'
    complete = read_json(directory / 'fairbench/complete.json')
    assert complete['status'] == 'complete' and not complete['dry_run']
    summary = read_json(directory / 'fairbench/summary.json')
    patients = read_csv(directory / 'fairbench/publication/patients.tsv', sep='\t')
    original = {r['patient_id']: r for r in read_json(directory / 'patients.json')['cases']}
    assert patients.patient_id.is_unique and len(patients) == summary['paired_cases']
    assert patients.original_rank.eq(patients.replayed_original_rank).all()
    clusters = [cluster_label(original[p]['source_publication']) for p in patients.patient_id]
    changes = np.column_stack([patients.original_rank.le(k).astype(float) - patients.fairbench_rank.le(k).astype(float) for k in KS])
    low, high, count = interval(changes, clusters, 'exomiser-reassessment')
    stored = read_csv(directory / 'fairbench/publication/accuracy.tsv', sep='\t').set_index('top_k')
    for i, k in enumerate(KS):
        before = patients.fairbench_rank.le(k).astype(float)
        after = patients.original_rank.le(k).astype(float)
        assert abs(stored.loc[k, 'inflation_percentage_points'] - changes[:, i].mean() * 100) < 1e-9
        rows.append(dict(system='exomiser', cohort='PhEval public cases', comparison='reproduced_reference',
                         target='gene', top_k=k, n=len(patients), publications=count,
                         historical_percent=100 * before.mean(), reference_percent=100 * after.mean(),
                         difference_pp=100 * changes[:, i].mean(), ci_low_pp=low[i], ci_high_pp=high[i],
                         increased_credit=int((changes[:, i] > 0).sum()), decreased_credit=int((changes[:, i] < 0).sum()),
                         interval_source='calculated_for_results_draft'))
    fidelities['exomiser'] = dict(reference='All gene scores/ranks reproduced for each included case',
                                  full_reference_cases=4677, reproduced_cases=4676, mismatches=1,
                                  scope=summary['scope'], limitations=[summary['date_limitation'], summary['provenance_limit'], summary['interpretation']])
    flows.append(dict(system='exomiser', cohort='PhEval public cases', original_entries=4677, paired_entries=len(patients)))
    save('reassessment-exomiser-eligibility', read_csv(directory / 'fairbench/publication/eligibility.tsv', sep='\t'))
    for system in ['lirical', 'phen2gene', 'phen2disease']:
        directory = ROOT / 'original_benchmarks' / system / 'original_benchmark_2026-10-30'
        assert read_json(directory / 'complete.json')['status'] == 'complete'
        fidelities[system] = read_json(directory / 'publication/fidelity.json')
        primary = read_csv(directory / 'publication/primary.csv')
        patient_rows = read_csv(directory / 'publication/patients.csv')
        if system == 'phen2gene':
            selected = primary[primary.comparison.isin(['knowledge_timing', 'released_vs_historical'])]
            flows.append(dict(system=system, cohort='Authors public inputs', original_entries=281, paired_entries=155))
        elif system == 'lirical':
            selected = primary
            flows.append(dict(system=system, cohort='public384', original_entries=384, paired_entries=313))
        else:
            selected = primary[primary.n.gt(0)]
            flow = read_csv(directory / 'publication/flow.csv')
            for cohort, group in flow.groupby('cohort'):
                counts = group.set_index('stage').n
                flows.append(dict(system=system, cohort=cohort, original_entries=int(counts['selected_original_entries']),
                                  paired_entries=int(counts['eligible_pairs'])))
        for r in selected.to_dict('records'):
            is_p2g = system == 'phen2gene'
            eligible = patient_rows[patient_rows.exclusion.isna()]
            if not is_p2g:
                eligible = eligible[eligible.cohort.eq(r['cohort'])]
            assert len(eligible) == r['n']
            k = r['top_k']
            def credits(arm):
                if is_p2g:
                    return eligible[arm + '_truth_present'].eq(True) & eligible[arm + '_paper_rank'].le(k)
                if system == 'lirical':
                    return eligible[arm + '_disease_present'].eq(True) & eligible[arm + '_disease_native_rank'].le(k)
                return np.where(eligible[arm + '_gene_present'].eq(True),
                                np.clip((k - eligible[arm + '_gene_best'] + 1) / eligible[arm + '_gene_tie_count'], 0, 1), 0.)
            left, right = np.asarray(credits(r['reference_arm']), dtype=float), np.asarray(credits('historical'), dtype=float)
            assert abs(left.mean() * 100 - r['reference_percent']) < 1e-9
            assert abs(right.mean() * 100 - r['comparator_percent' if is_p2g else 'historical_percent']) < 1e-9
            rows.append(dict(system=system, cohort='Authors public inputs' if is_p2g else r['cohort'],
                             comparison=r['comparison'] if is_p2g else 'reconstructed_reference',
                             target='disease' if system == 'lirical' else 'gene', top_k=r['top_k'], n=r['n'],
                             publications=r['publication_clusters'], reference_percent=r['reference_percent'],
                             historical_percent=r['comparator_percent' if is_p2g else 'historical_percent'],
                             difference_pp=r['difference_pp'], ci_low_pp=r['difference_ci_low_pp'], ci_high_pp=r['difference_ci_high_pp'],
                             increased_credit=r['reference_only' if is_p2g else 'higher_reference_success_probability'],
                             decreased_credit=r['comparator_only' if is_p2g else 'higher_historical_success_probability'],
                             interval_source='unchanged_completed_run_report'))
        save('reassessment-' + system + '-primary', primary)
        save('reassessment-' + system + '-case-decisions', read_csv(directory / 'publication/patients.csv'))
    result = pd.DataFrame(rows)
    assert np.allclose(result.reference_percent - result.historical_percent, result.difference_pp, atol=1e-9)
    save('reassessment-summary', result)
    save('reassessment-coverage', pd.DataFrame(flows))
    (TABLES / 'reassessment-fidelity.json').write_text(json.dumps(fidelities, indent=2) + '\n')


def run():
    TABLES.mkdir(parents=True, exist_ok=True)
    facts = main_tables()
    reassessments()
    provenance = dict(source_bundle=str(BUNDLE.relative_to(PROJECT)),
                      source_bundle_receipt=json.loads((BUNDLE / 'collection-complete.json').read_text()),
                      inputs=list(INPUTS.values()), analysis_sha256=digest(Path(__file__)),
                      python=platform.python_version(), numpy=np.__version__, pandas=pd.__version__,
                      statistics=dict(main_and_exomiser_reassessment='10000 source-publication cluster bootstrap replicates; patient-weighted paired mean; 95% percentile intervals',
                                      seed=SEED, subset_seed='base plus first eight SHA256 bytes of the subset label, big-endian',
                                      generator='PCG64', quantiles='linear',
                                      other_reassessments='Retain the completed reports and their 10000-replicate publication-cluster intervals unchanged',
                                      scope='Exploratory uncertainty; not adjusted for multiple comparisons; does not cover resource reconstruction or dating error'),
                      facts=facts)
    (TABLES / 'analysis-provenance.json').write_text(json.dumps(provenance, indent=2) + '\n')
    print(json.dumps(facts, indent=2))


if __name__ == '__main__':
    run()
