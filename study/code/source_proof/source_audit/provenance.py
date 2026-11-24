"""Rebuild publication-support classes and score accounting without reranking.

Adapted from the author's round12/verify.py and endpoint_accounting.py. The raw
resource join is rerun here; saved categories are comparison targets, not inputs
to classification. Every disease associated with the causal gene is included.
"""
import csv
import hashlib
import json
import math
import re

import numpy as np
import pandas as pd

from .integrity import require, read_json, sha, write_csv, write_json

GROUPS = ('all_exclusive', 'some_exclusive', 'none_exclusive', 'gene_absent')
SEED, REPLICATES = 20261111, 10000


def reference_set(value):
    sources = set()
    for token in re.split(r'[;|]', value):
        token = token.strip()
        if not token:
            continue
        if re.fullmatch(r'PMID:[1-9][0-9]*', token, re.I):
            sources.add(token.upper())
        else:
            token = re.sub(r'^https?://(?:dx\.)?doi\.org/', 'DOI:', token, flags=re.I)
            sources.add('DOI:' + token[4:].lower()
                        if re.fullmatch(r'DOI:10\.[0-9]{4,9}/\S+', token, re.I) else 'UNKNOWN')
    return frozenset(sources or {'UNKNOWN'})


def category(total, own):
    require(0 <= own <= total, 'Invalid annotation counts')
    return ('gene_absent' if total == 0 else 'all_exclusive' if own == total
            else 'some_exclusive' if own else 'none_exclusive')


def annotation_index(folder):
    # Only whole lines beginning with # are metadata. A # inside a disease
    # name or another field is data; pandas comment='#' truncates such rows.
    # Match the native-trace audit's line-filter idiom in fresh.py.
    with (folder / 'phenotype.hpoa').open(encoding='utf-8-sig', newline='') as stream:
        hpo = pd.DataFrame(csv.DictReader((line for line in stream if not line.startswith('#')),
                                         delimiter='\t')).fillna('')
    require({'database_id', 'hpo_id', 'qualifier', 'reference'} <= set(hpo.columns), 'Unsupported HPOA layout')
    positive = hpo[hpo.qualifier.eq('')].copy()
    positive['sources'] = positive.reference.map({x: reference_set(x) for x in positive.reference.unique()})
    # Union ALL positive supports before deciding exclusivity. A second external
    # or unknown reference defeats exclusivity even when another row cites only
    # the case publication. Zero-frequency positive rows follow the evaluated
    # normalizers' policy; they are not silently reinterpreted here.
    supports = positive.groupby(['database_id', 'hpo_id']).sources.agg(lambda x: frozenset().union(*x))
    owners = supports.map(lambda x: next(iter(x)) if len(x) == 1 and 'UNKNOWN' not in x else 'KEEP')
    gene = pd.read_csv(folder / 'genes_to_phenotype.txt', sep='\t', dtype=str).fillna('')
    require({'ncbi_gene_id', 'disease_id', 'hpo_id'} <= set(gene.columns), 'Unsupported gene annotation layout')
    keys = pd.MultiIndex.from_arrays([gene.disease_id, gene.hpo_id])
    gene['owner'] = owners.reindex(keys).fillna('KEEP').to_numpy()
    gene['recorded_support'] = [';'.join(sorted(x)) if isinstance(x, frozenset) else 'UNKNOWN'
                                for x in supports.reindex(keys)]
    return gene


def classify(pair, gene):
    require(not pair.patient_id.duplicated().any(), 'Duplicate paired patient')
    for side in ('baseline', 'latest'):
        require(pair['outcome_' + side].isin(['ranked', 'not_ranked']).all(), 'Failed or missing outcomes cannot be zero credit')
        require(pair['top1_credit_' + side].between(0, 1).all(), 'Invalid fractional credit')
    require(pair.dataset_date_latest.eq('2026-09-03').all(), 'This frozen audit requires its declared endpoint')
    require(pair.entrez_id.notna().all(), 'Missing causal gene identifier')
    pair = pair.copy()
    pair['gene_id'] = pair.entrez_id.astype('int64').astype(str)
    totals = gene.groupby('ncbi_gene_id').size().to_dict()
    owners = gene.groupby(['ncbi_gene_id', 'owner']).size().to_dict()
    pair['annotation_rows'] = [totals.get(g, 0) for g in pair.gene_id]
    pair['own_only_rows'] = [owners.get((g, p), 0) for g, p in zip(pair.gene_id, pair.publication_cluster)]
    pair['category'] = [category(t, o) for t, o in zip(pair.annotation_rows, pair.own_only_rows)]
    return pair


def verify_consumed_profiles(root, gene):
    """Reconstruct profile bytes and match their saved native-input identities.

    This endpoint has no omitted or redirected annotation terms. Require that
    recorded property before using the direct join; do not extend this shortcut
    silently to an older ontology. No diagnostic database is replaced or scored.
    """
    reports = {}
    for system in ('phrank', 'phen2disease'):
        held = [x for x in read_json(root / f'snapshot-evidence-{system}.json')
                if x['dataset_id'] == 'hpo_2026-09-03']
        require(len(held) == 1, 'Ambiguous endpoint normalization receipt')
        record = held[0]['status']['provenance']
        require(record['sources']['genes_to_phenotype.txt']['sha256'] == sha(root/'hpo/genes_to_phenotype.txt'),
                'Audited gene file is not the recorded consumed source')
        require(record['annotations']['omitted_unresolved_rows'] == 0 and
                record['annotations']['resolved_alias_rows'] == 0, 'Direct endpoint profile reconstruction no longer applies')
        require(record['annotations']['source_rows'] == len(gene), 'Source row count changed')
        outputs = {}
        if system == 'phrank':
            pairs = sorted(set(zip(gene.hpo_id, gene.ncbi_gene_id)))
            data = ''.join(term+'\t'+gid+'\n' for term, gid in pairs).encode()
            outputs['annotations'] = hashlib.sha256(data).hexdigest()
        else:
            for name, key, value in [('disease-phenotypes.json', 'disease_id', 'hpo_id'),
                                     ('disease-genes.json', 'disease_id', 'ncbi_gene_id'),
                                     ('gene-symbols.json', 'ncbi_gene_id', 'gene_symbol')]:
                mapping = {}
                for k, v in zip(gene[key], gene[value]):
                    mapping.setdefault(k, set()).add(v)
                data = (json.dumps({k: sorted(v) for k, v in mapping.items()}, indent=2, sort_keys=True)+'\n').encode()
                outputs[name] = hashlib.sha256(data).hexdigest()
        for name, checksum in outputs.items():
            require(checksum == record['outputs'][name]['sha256'], 'Rebuilt profile differs from recorded native input: '+name)
        reports[system] = outputs
    return reports


def account(system, pair):
    publications = sorted(pair.publication_cluster.unique())
    codes = pd.Categorical(pair.publication_cluster, categories=publications).codes
    counts = np.bincount(codes, minlength=len(publications))
    before = pair.top1_credit_baseline.to_numpy()
    final = pair.top1_credit_latest.to_numpy()
    draws = np.random.default_rng(SEED).integers(0, len(publications), size=(REPLICATES, len(publications)))
    denominators = counts[draws].sum(axis=1)
    total_final = np.bincount(codes, weights=final, minlength=len(publications))[draws].sum(axis=1)
    require(np.all(total_final > 0), 'Undefined credit-share draw; do not silently discard it')
    total_credit = math.fsum(final)
    summaries, endpoint_draws, temporal_draws, share_draws = [], [], [], []
    equal = zero = False
    for group in GROUPS:
        mask = pair.category.eq(group).to_numpy()
        u, v = math.fsum(final[mask]), math.fsum(before[mask])
        bypub = lambda values: np.bincount(codes, weights=np.where(mask, values, 0), minlength=len(publications))[draws].sum(axis=1)
        endpoint = 100 * bypub(final) / denominators
        temporal = 100 * bypub(final - before) / denominators
        # Credit-share intervals need a resampled credit denominator, not a
        # rescaled interval for percentage-point contributions.
        share = 100 * bypub(final) / total_final
        endpoint_draws.append(endpoint); temporal_draws.append(temporal); share_draws.append(share)
        lo, hi = np.percentile(endpoint, [2.5, 97.5])
        clo, chi = np.percentile(temporal, [2.5, 97.5])
        slo, shi = np.percentile(share, [2.5, 97.5])
        difference = (final - before)[mask]
        n = int(mask.sum())
        summaries.append(dict(system=system, category=group, patients=n,
            publications=int(pair.loc[mask, 'publication_cluster'].nunique()),
            subgroup_historical_pct=100*v/n if n else None, subgroup_final_pct=100*u/n if n else None,
            baseline_credit_sum=v, endpoint_credit_sum=u,
            endpoint_contribution_pp=100*u/len(pair), endpoint_ci95_low_pp=lo, endpoint_ci95_high_pp=hi,
            endpoint_credit_share_pct=100*u/total_credit, share_ci95_low_pct=slo, share_ci95_high_pct=shi,
            temporal_contribution_pp=100*(u-v)/len(pair), temporal_ci95_low_pp=clo, temporal_ci95_high_pp=chi,
            gained=int((difference > 1e-12).sum()), lost=int((difference < -1e-12).sum()),
            unchanged=int((np.abs(difference) <= 1e-12).sum())))
        if group == 'all_exclusive':
            zero = bool(np.all(before[mask] == 0))
            equal = bool(np.array_equal(endpoint, temporal))
            require(not zero or equal, 'Zero-baseline identity failed')
    np.testing.assert_allclose(np.sum(endpoint_draws, axis=0), 100*total_final/denominators, rtol=0, atol=1e-10)
    np.testing.assert_allclose(np.sum(share_draws, axis=0), 100, rtol=0, atol=1e-10)
    expected_change = 100*np.bincount(codes, weights=final-before)[draws].sum(axis=1)/denominators
    np.testing.assert_allclose(np.sum(temporal_draws, axis=0), expected_change, rtol=0, atol=1e-10)
    return summaries, dict(cases=len(pair), publications=len(publications),
        all_exclusive_baseline_credit_zero=zero, all_exclusive_endpoint_and_temporal_draws_identical=equal,
        draws_sha256=hashlib.sha256(draws.astype('<i8').tobytes()).hexdigest())


def run(root, output):
    gene = annotation_index(root / 'hpo')
    consumed_profiles = verify_consumed_profiles(root, gene)
    summaries, details, causal_genes, all_exclusive_patients = [], {}, set(), {}
    for system in ('phrank', 'phen2disease'):
        pair = classify(pd.read_csv(root / f'pairs-{system}.csv', low_memory=False), gene)
        expected = pd.read_csv(root / 'expected' / f'accounting-{system}.csv', dtype={'gene_id': str})
        # A sorted full outer identity check prevents accidentally verifying only
        # intersecting patients when a cohort changes.
        fields = ['patient_id', 'publication_cluster', 'gene_id', 'category', 'annotation_rows', 'own_only_rows']
        pd.testing.assert_frame_equal(pair[fields].sort_values('patient_id').reset_index(drop=True),
            expected[fields].sort_values('patient_id').reset_index(drop=True), check_dtype=False)
        rows, detail = account(system, pair)
        all_exclusive_patients[system] = set(pair.loc[pair.category.eq('all_exclusive'), 'patient_id'])
        summaries.extend(rows); details[system] = detail
        causal_genes.update(pair.gene_id)
        pair[['patient_id', 'publication_cluster', 'gene_id', 'category', 'annotation_rows', 'own_only_rows',
              'dataset_id_baseline', 'dataset_date_baseline', 'dataset_id_latest', 'dataset_date_latest',
              'top1_credit_baseline', 'top1_credit_latest', 'outcome_baseline', 'outcome_latest']].to_csv(
                  output / f'cases-{system}.csv', index=False, lineterminator='\n')
    require(all_exclusive_patients['phrank'] == all_exclusive_patients['phen2disease'],
            'The manuscript shared-patient statement no longer holds')
    actual = pd.DataFrame(summaries)
    expected = pd.read_csv(root / 'expected' / 'provenance-endpoint-summary.csv')
    pd.testing.assert_frame_equal(actual, expected, check_dtype=False, check_exact=False, rtol=0, atol=1e-10)
    actual.to_csv(output / 'provenance-summary.csv', index=False, lineterminator='\n')
    # Witness rows join each case's causal gene to all disease/term supports.
    # Row ordinals identify parsed data rows, not physical lines with comments.
    witness = gene[gene.ncbi_gene_id.isin(causal_genes)].copy()
    witness.insert(0, 'gene_file_data_row', witness.index + 1)
    witness.to_csv(output / 'annotation-witnesses.csv', index=False, lineterminator='\n')
    report = dict(status='verified', systems=details, bootstrap_replicates=REPLICATES, seed=SEED,
        reconstructed_profiles_match_recorded_native_inputs=consumed_profiles,
        same_all_exclusive_patients_in_both_systems=True,
        source_relationship='Exclusive recorded publication support, not unique patient identity or complete literature provenance',
        interpretation='Descriptive accounting; no causal fraction or removal effect is inferred',
        scope='Frozen original Phrank and Phen2Disease cohorts; regenerate after consequential corrections',
        new_native_runs=0, resource_rows_changed=0)
    write_json(output / 'provenance-verification.json', report)
    return report
