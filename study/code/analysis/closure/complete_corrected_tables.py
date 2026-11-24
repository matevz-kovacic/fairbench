"""Recompute supporting tables from corrected native records, read-only.

This is downstream analysis, not a change to any frozen runner. In particular,
donors are joined by the VCF hash actually recorded by the native evaluation;
a similar patient name is insufficient to establish background identity.
"""
import argparse
import hashlib
import importlib.util
import json
from pathlib import Path
import shutil

import numpy as np
import pandas as pd

HERE = Path(__file__).resolve().parent
PROJECT = HERE.parents[2]
ROOT = HERE / 'corrected-analysis'
SYSTEMS = ['exomiser', 'lirical', 'phrank', 'phen2disease']


def load_module(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    result = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(result)
    return result


stats = load_module('corrected_statistics', PROJECT/'paper/results-work/analyze.py')
saved = load_module('corrected_saved_helpers', PROJECT/'paper/reviewer-followup/analyze_saved.py')


def sha(path):
    with Path(path).open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def require(condition, message):
    if not condition:
        raise ValueError(message)


def save_json(path, obj):
    path.write_text(json.dumps(obj, indent=2, ensure_ascii=True, allow_nan=False)+'\n',
                    encoding='utf-8', newline='\n')


def write_csv(path, values):
    pd.DataFrame(values).to_csv(path, index=False, lineterminator='\n')


def read_system(system):
    folder = ROOT/system
    report = json.loads((folder/'verification.json').read_text())
    require(report['status'] == 'corrected_temporal_pairs_verified', 'Unverified primary analysis')
    pair = pd.read_csv(folder/'pairs.csv', float_precision='round_trip')
    records = pd.read_csv(folder/'records.csv', float_precision='round_trip')
    identities = []
    for row in records[records.dataset_index.eq(0)].itertuples():
        gene = json.loads(row.diagnostics)['expected_gene']
        identities.append(dict(patient_id=row.patient_id, gene=gene['hgnc_id'],
                               gene_symbol=gene['symbol'], entrez_id=str(gene['entrez_id'])))
    pair = pair.merge(pd.DataFrame(identities), on='patient_id', validate='one_to_one')
    require(len(pair) == report['definitive_patients'], 'Cohort drift')
    require(set(records.patient_id) == set(pair.patient_id), 'Records/pairs cohort mismatch')
    require(set(records.outcome) <= {'ranked', 'not_ranked'}, 'Failed outcomes must not become zero credit')
    return pair, records, report


def donor_assignment(system, pair, records, out):
    path = HERE/'background-input-roster.json'
    require(sha(path) == '5a8ce8e832dd30583a86fa066862eeb8ac46eacb07cc080ff9df77f382e13da6',
            'Frozen background roster changed')
    roster = json.loads(path.read_text())['rows']
    by_key = {}
    for row in roster:
        by_key.setdefault((row['patient_id'], row['vcf_sha256']), []).append(row)
    assignments = []
    for patient, group in records.groupby('patient_id', sort=True):
        hashes = {json.loads(d)['input_sha256'] for d in group.diagnostics}
        require(len(hashes) == 1, 'VCF changed between resource states: '+patient)
        vcf_hash = next(iter(hashes))
        matches = by_key.get((patient, vcf_hash), [])
        require(matches, 'Consumed VCF has no background receipt: '+patient)
        signatures = {(r['background']['sample'], r['background_sha256']) for r in matches}
        require(len(signatures) == 1, 'Ambiguous donor identity: '+patient)
        sample, background_sha = next(iter(signatures))
        assignments.append(dict(patient_id=patient, background_sample=sample,
            background_sha256=background_sha, consumed_vcf_sha256=vcf_hash,
            population=matches[0]['background']['population'],
            superpopulation=matches[0]['background']['superpopulation'],
            receipt_sha256=';'.join(sorted({r['manifest_sha256'] for r in matches}))))
    joined = pair.merge(pd.DataFrame(assignments), on='patient_id', validate='one_to_one')
    write_csv(out/'background-assignments.csv', assignments)
    changes = np.column_stack([joined[f'top{k}_credit_latest']-joined[f'top{k}_credit_baseline']
                               for k in stats.KS])
    low, high, donors = stats.interval(changes, joined.background_sample,
                                     system+'\nbackground_sensitivity\n'+'\n'.join(sorted(joined.patient_id)))
    sizes = joined.groupby('background_sample').size()
    rows = [dict(system=system, top_k=k, n=len(joined), donors=donors,
                 smallest_donor_group=int(sizes.min()), median_donor_group=float(sizes.median()),
                 largest_donor_group=int(sizes.max()), difference_pp=float(100*changes[:,i].mean()),
                 ci_low_pp=float(low[i]), ci_high_pp=float(high[i]),
                 scope='Paired donor-cluster sensitivity; not a joint publication/donor interval')
            for i, k in enumerate(stats.KS)]
    write_csv(out/'background-cluster-sensitivity.csv', rows)
    return dict(donors=donors, cases=len(joined), raw_vcfs_rehashed_here=False,
                linkage='Native consumed VCF hash to frozen preparation receipt')


def one_system(system):
    pair, records, verification = read_system(system)
    out = ROOT/system/'supporting'
    out.mkdir(exist_ok=True)
    write_csv(out/'enriched-pairs.csv', pair)
    summaries, presence, weights, terms, coverage = [], [], [], [], []
    for days in [30, 90, 180]:
        group = pair[pair.baseline_age_days.le(days)]
        if group.publication_cluster.nunique() > 1:
            summaries.extend(stats.summarize_pairs(group, system, f'baseline_within_{days}_days'))
    # These are the finite, previously flagged identity candidates. Excluding
    # them is a robustness check, not an assertion that they are duplicates.
    flagged_path = PROJECT/'paper/reviewer-followup/derived/possible-cross-publication-duplicates.csv'
    flagged = set(pd.read_csv(flagged_path).patient_id)
    group = pair[~pair.patient_id.isin(flagged)]
    summaries.extend(stats.summarize_pairs(group, system, 'excluding_identity_audit_candidates'))
    for k in stats.KS:
        for name, (n, contribution) in saved.contributions(pair, k).items():
            presence.append(dict(system=system, stratum='all', top_k=k, group=name,
                cases=n, denominator=len(pair), contribution_pp=contribution,
                total_change_pp=100*(pair[f'top{k}_credit_latest']-pair[f'top{k}_credit_baseline']).mean()))
    for column in ['gene', 'publication_cluster', 'disease_ids_baseline']:
        sizes = pair.groupby(column).size().sort_values(ascending=False)
        for k in stats.KS:
            before = pair.groupby(column)[f'top{k}_credit_baseline'].mean()
            after = pair.groupby(column)[f'top{k}_credit_latest'].mean()
            weights.append(dict(system=system, equal_weight_unit=column, units=len(sizes),
                cases=len(pair), top_k=k, baseline_percent=100*before.mean(),
                endpoint_percent=100*after.mean(), change_pp=100*(after-before).mean(),
                largest_unit_cases=int(sizes.iloc[0]),
                top_ten_unit_case_share_percent=100*sizes.head(10).sum()/len(pair)))
    for row in records.itertuples():
        diag = json.loads(row.diagnostics)
        available = 'unavailable_hpo_ids' in diag
        source = diag.get('source_hpo_ids', diag.get('native_inputs', {}).get('observedPhenotypicFeatures'))
        terms.append(dict(patient_id=row.patient_id, dataset_id=row.dataset_id,
            check_status='recorded' if available else 'not_recorded',
            source_term_count=None if source is None else len(set(source)),
            missing_term_count=len(diag.get('unavailable_hpo_ids', [])) if available else None,
            mapped_term_count=len(diag.get('mapped_hpo_ids', {})) if available else None))
    term_frame = pd.DataFrame(terms)
    checks = saved.representation_checks(pair, term_frame)
    for criterion in ['no_missing_terms_both', 'no_missing_or_mapped_terms_both']:
        group = pair[pair.patient_id.isin(checks.loc[checks[criterion], 'patient_id'])]
        if group.publication_cluster.nunique() > 1:
            summaries.extend(stats.summarize_pairs(group, system, criterion))
    for dataset, group in term_frame.groupby('dataset_id'):
        checked = group[group.check_status.eq('recorded')]
        coverage.append(dict(system=system, dataset_id=dataset, cases=len(group), checked_cases=len(checked),
            cases_with_missing=None if checked.empty else int(checked.missing_term_count.gt(0).sum()),
            cases_with_mapped=None if checked.empty else int(checked.mapped_term_count.gt(0).sum())))
    write_csv(out/'sensitivity-estimates.csv', summaries)
    write_csv(out/'presence-contributions.csv', presence)
    write_csv(out/'balanced-weighting.csv', weights)
    write_csv(out/'phenotype-compatibility.csv', checks)
    write_csv(out/'phenotype-coverage.csv', coverage)
    # Signed inputs are counted from the frozen catalogue, not reconstructed
    # from a disease profile. The latter would conflate patients and knowledge.
    catalogue = HERE/'frozen-catalogues/9dfee432bc55fb87f578-patients.jsonl'
    require(sha(catalogue) == 'f76c8b464eb9eca10dbaa682b2048bf53ecd8f56ead47f42023562bacfb78bde',
            'Signed catalogue changed')
    wanted = set(pair.patient_id)
    input_rows = []
    with catalogue.open(encoding='utf-8') as stream:
        for line in stream:
            row = json.loads(line)
            if row['patient_id'] in wanted:
                input_rows.append(dict(patient_id=row['patient_id'], sex=row['sex'],
                    observed_terms=len(set(row['hpo_ids'])), excluded_terms=len(set(row['excluded_hpo_ids'])),
                    patient_source_sha256=row['source_sha256']))
    inputs = pd.DataFrame(input_rows)
    require(set(inputs.patient_id) == wanted and inputs.patient_id.is_unique, 'Input inventory mismatch')
    write_csv(out/'patient-input-counts.csv', inputs)
    donor = donor_assignment(system, pair, records, out) if system in ['exomiser', 'lirical'] else None
    report = dict(system=system, cases=len(pair), publications=int(pair.publication_cluster.nunique()),
        observed_terms=int(inputs.observed_terms.sum()), excluded_terms=int(inputs.excluded_terms.sum()),
        cases_with_excluded_terms=int(inputs.excluded_terms.gt(0).sum()),
        identity_candidates_excluded_in_sensitivity=len(wanted & flagged), donor_check=donor,
        source_analysis_sha256=sha(ROOT/system/'verification.json'),
        source_records_sha256=sha(ROOT/system/'records.csv'), source_pairs_sha256=sha(ROOT/system/'pairs.csv'),
        code_sha256=sha(Path(__file__)),
        outputs={p.name: sha(p) for p in sorted(out.glob('*.csv'))},
        scope='Corrected temporal analyses; no source-removal intervention; no discovery-label certification')
    save_json(out/'verification.json', report)
    print(json.dumps({k: report[k] for k in ['system','cases','observed_terms','excluded_terms','donor_check']}))


def all_systems():
    loaded = {s: read_system(s) for s in SYSTEMS}
    shared = set.intersection(*(set(x[0].patient_id) for x in loaded.values()))
    require(shared, 'Empty matched cohort')
    out = ROOT/'combined'
    out.mkdir(exist_ok=True)
    rows, flows, trajectories, fixed = [], [], [], []
    for system, (pair, records, verification) in loaded.items():
        for name, group in [('all_eligible', pair), ('shared_eligible', pair[pair.patient_id.isin(shared)])]:
            rows.extend(stats.summarize_pairs(group, system, name))
        earliest_later = records.loc[records.dataset_index.gt(0), 'dataset_date'].min()
        fixed_ids = set(records.loc[records.dataset_date.eq(earliest_later)&records.dataset_index.gt(0), 'patient_id'])
        baseline = pair.set_index('patient_id')
        for date, group in records.groupby('dataset_date', sort=True):
            for label, subset in [('release_eligible', group[group.dataset_index.gt(0)]),
                                   ('first_later_release_fixed', group[group.patient_id.isin(fixed_ids)])]:
                if subset.empty or (label.endswith('_fixed') and date < earliest_later):
                    continue
                if label.endswith('_fixed'):
                    require(set(subset.patient_id) == fixed_ids, 'Incomplete fixed cohort')
                before = baseline.loc[subset.patient_id]
                for k in stats.KS:
                    b = 100*before[f'top{k}_credit_baseline'].mean()
                    a = 100*subset[f'top{k}_credit'].mean()
                    record = dict(system=system, dataset_date=date, subset=label, top_k=k,
                        n=len(subset), baseline_percent=b, later_percent=a, difference_pp=a-b)
                    (fixed if label.endswith('_fixed') else trajectories).append(record)
        flows.append(dict(system=system, source_cases=10377, eligible_cases=len(pair),
            excluded_cases=10377-len(pair), publications=int(pair.publication_cluster.nunique()),
            evaluations=len(records), snapshots=int(records.dataset_id.nunique()),
            earliest_snapshot=records.dataset_date.min(), latest_snapshot=records.dataset_date.max(),
            baseline_age_median_days=float(pair.baseline_age_days.median()),
            baseline_age_max_days=int(pair.baseline_age_days.max()),
            latest_lag_median_days=float(pair.later_lag_days.median()),
            baseline_not_ranked=int(pair.outcome_baseline.eq('not_ranked').sum()),
            latest_not_ranked=int(pair.outcome_latest.eq('not_ranked').sum())))
    write_csv(out/'main-summary.csv', rows)
    write_csv(out/'main-cohort-flow.csv', flows)
    write_csv(out/'main-trajectories.csv', trajectories)
    write_csv(out/'main-fixed-cohort-trajectories.csv', fixed)
    write_csv(out/'shared-patients.csv', [dict(patient_id=p) for p in sorted(shared)])
    # Reuse the reviewed endpoint/concentration calculations in a separate
    # input tree. Never repoint or overwrite the frozen reviewer input files.
    audit = load_module('corrected_endpoint_audit', PROJECT/'paper/reviewer-followup/audit_reviewer2.py')
    audit.HERE = ROOT/'endpoint-audit'
    audit.OUT = audit.HERE/'outputs'
    (audit.HERE/'derived').mkdir(parents=True, exist_ok=True)
    (audit.OUT/'inputs').mkdir(parents=True, exist_ok=True)
    for system, (pair, records, _) in loaded.items():
        write_csv(audit.HERE/'derived'/f'pairs-{system}.csv', pair)
        write_csv(audit.OUT/'inputs'/f'{system}-records.csv', records)
    relative = 'derived/snapshot-evidence-exomiser.json'
    shutil.copyfile(PROJECT/'paper/reviewer-followup'/relative, audit.HERE/relative)
    relative = 'exomiser-reassessment-evidence/records/publication/native_case_ranks.csv'
    (audit.HERE/relative).parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(PROJECT/'paper/reviewer-followup'/relative, audit.HERE/relative)
    tables, audit_summary = audit.calculate()
    for name, frame in tables.items():
        write_csv(audit.OUT/(name+'.csv'), frame)
    audit_summary['classifications'] = ('Case-date corrections applied. Original discovery/evidence labels '
                                       'remain provisional and are not certified by this calculation.')
    audit_summary['scope'] = 'Downstream calculations on the corrected native record assembly; no additional scoring here'
    audit_summary['calculation_code_sha256'] = sha(PROJECT/'paper/reviewer-followup/audit_reviewer2.py')
    save_json(audit.OUT/'summary.json', audit_summary)
    report = dict(shared_cases=len(shared), shared_equals_lirical=shared == set(loaded['lirical'][0].patient_id),
        systems={s: sha(ROOT/s/'verification.json') for s in SYSTEMS},
        code_sha256=sha(Path(__file__)), outputs={p.name: sha(p) for p in sorted(out.glob('*.csv'))},
        endpoint_outputs={p.name: sha(p) for p in sorted(audit.OUT.glob('*.csv'))},
        provisional_discovery_classification_used=False, manuscript_updated=False)
    save_json(out/'verification.json', report)
    print(json.dumps(report))


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('system', choices=SYSTEMS+['all'])
    args = parser.parse_args()
    all_systems() if args.system == 'all' else one_system(args.system)
