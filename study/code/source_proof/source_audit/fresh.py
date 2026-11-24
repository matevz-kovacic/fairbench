"""Validate exported fresh runs and optional native traces without reranking."""
from collections import Counter
from contextlib import closing
import csv
import gzip
import hashlib
import io
import json
import re
import sqlite3
import pandas as pd

from .integrity import require, read_json, safe_path, sha, write_csv, write_json
from .provenance import reference_set, annotation_index, classify, account


def unpack_checked(folder, identity):
    path = safe_path(folder, identity['stored_path'])
    require(sha(path) == identity['stored_sha256'], 'Changed compressed trace')
    with gzip.open(path, 'rb') as stream:
        data = stream.read()
    require(len(data) == identity['raw_bytes'] and hashlib.sha256(data).hexdigest() == identity['raw_sha256'],
            'Changed decompressed trace')
    return data


def compare_rank(candidates, result):
    diagnostics = json.loads(result['diagnostics'])
    truth = diagnostics['expected_gene']
    matches = [r for r in candidates if any(value and r.get('identifiers', {}).get(key) == value
                                          for key, value in truth.items() if key in ('entrez_id', 'ensembl_id', 'hgnc_id'))]
    require(len(matches) <= 1, 'Ambiguous truth identifier in captured candidates')
    require(len(candidates) == result['candidate_count'], 'Candidate count differs from primary run')
    if not matches:
        require(result['outcome'] == 'not_ranked', 'Candidate absence differs from primary run')
        return
    require(result['outcome'] == 'ranked', 'Candidate presence differs from primary run')
    score = matches[0]['score']
    higher = sum(r['score'] > score for r in candidates)
    tied = sum(r['score'] == score for r in candidates)
    require((higher, tied) == (result['higher_score_count'], result['tied_score_count']), 'Rank/tie differs from primary run')
    for k in (1, 3, 10):
        credit = min(max(k-higher, 0), tied)/tied
        require(abs(credit-result['top' + str(k) + '_credit']) < 1e-10, 'Fractional credit differs from primary run')


def content_hashes(value, prefix=''):
    """Compare resource identities without machine-specific temporary paths."""
    found = {}
    if isinstance(value, dict):
        for key, item in value.items():
            if key == 'sha256' and isinstance(item, str):
                found[prefix + '/sha256'] = item
            else:
                found.update(content_hashes(item, prefix + '/' + key))
    elif isinstance(value, list):
        for index, item in enumerate(value):
            found.update(content_hashes(item, prefix + '/' + str(index)))
    return found


def lirical_witnesses(receipt, native, snapshot, snapshot_folder, metadata, result):
    publication = metadata['publication']
    source = 'PMID:' + str(publication['pmid']) if publication.get('pmid') else 'DOI:' + publication['doi'].lower()
    truth = json.loads(result['diagnostics'])['expected_gene']['entrez_id']
    diseases = {r['diseaseId']: r for r in native['analysisResults']
                if (r.get('genotypeLR') or {}).get('geneId', {}).get('id') == 'NCBIGene:' + str(truth)}
    text = unpack_checked(snapshot_folder, snapshot['files']['phenotype.hpoa']).decode('utf-8-sig')
    rows = csv.DictReader((line for line in io.StringIO(text) if not line.startswith('#')), delimiter='\t')
    grouped = {}
    for row in rows:
        if row['database_id'] not in diseases or row['qualifier'] != '':
            continue
        key = (row['database_id'], row['hpo_id'])
        grouped.setdefault(key, set()).update(reference_set(row['reference']))
    observed = set(native['analysisData']['observedPhenotypicFeatures'])
    excluded = set(native['analysisData']['excludedPhenotypicFeatures'])
    return [dict(patient_id=receipt['patient_id'], dataset_id=receipt['dataset_id'],
        publication=source, gene_id=truth, disease_id=disease, hpo_id=term,
        recorded_support=';'.join(sorted(support)), exclusive_own_publication=(support == {source}),
        observed_query_exact_term=term in observed, excluded_query_exact_term=term in excluded,
        native_disease_posterior=diseases[disease]['posttestProbability'],
        evidence_level='Source-linked disease returned by native scorer; individual term effect not isolated')
        for (disease, term), support in sorted(grouped.items())]


def fresh_provenance(system, records, metadata, dataset_records, evidence, output):
    latest = '2026-09-03'
    raw_gene_hash = sha(evidence / 'hpo/genes_to_phenotype.txt')
    grouped = {}
    for result in records.values():
        grouped.setdefault(result['patient_id'], []).append(result)
    pairs, excluded = [], []
    for patient_id, cells in sorted(grouped.items()):
        before = [r for r in cells if r['dataset_index'] == 0]
        after = [r for r in cells if r['dataset_date'] == latest]
        require(len(before) <= 1 and len(after) <= 1, 'Ambiguous paired endpoint')
        if not before or not after or any(r['outcome'] not in ('ranked', 'not_ranked') for r in before+after):
            excluded.append(dict(patient_id=patient_id, reason='No valid recorded baseline/September pair; never imputed as zero'))
            continue
        a, b = before[0], after[0]
        primary = dataset_records[b['dataset_id']]['provenance']
        require(primary['sources']['genes_to_phenotype.txt']['sha256'] == raw_gene_hash,
                'Fresh endpoint annotations differ from the audited release')
        da, db = json.loads(a['diagnostics']), json.loads(b['diagnostics'])
        require(da['expected_gene'] == db['expected_gene'], 'Truth changed across paired runs')
        publication = metadata[patient_id]['publication']
        pub = 'PMID:' + str(publication['pmid']) if publication.get('pmid') else 'DOI:' + publication['doi'].lower()
        pair = dict(patient_id=patient_id, publication_cluster=pub, entrez_id=db['expected_gene']['entrez_id'])
        for suffix, cell in [('baseline', a), ('latest', b)]:
            for name in ('dataset_id', 'dataset_date', 'outcome', 'top1_credit'):
                pair[name + '_' + suffix] = cell[name]
        pairs.append(pair)
    if excluded:
        write_csv(output / f'fresh-{system}-unpaired.csv', excluded)
    if not pairs:
        return dict(paired_cases=0, unpaired_cases=len(excluded), status='no_valid_pairs_for_declared_endpoint')
    pair = classify(pd.DataFrame(pairs), annotation_index(evidence / 'hpo'))
    rows, detail = account(system, pair)
    pair.to_csv(output / f'fresh-{system}-cases.csv', index=False, lineterminator='\n')
    write_csv(output / f'fresh-{system}-summary.csv', rows)
    return dict(**detail, unpaired_cases=len(excluded), status='recomputed_from_fresh_valid_pairs',
                final_manuscript_cohort_certified=False,
                scope='Recorded valid baseline/September pairs only; exclusions listed; date adjudications not certified by this audit')


def primary_database(folder):
    # Original launchers export <system>/<study-date>/results.sqlite. Accept a
    # deliberately flattened export too; never pick a trace subtree or silently
    # choose one of several study generations.
    candidates = [folder/'results.sqlite'] if (folder/'results.sqlite').is_file() else []
    candidates += [p for p in folder.glob('*/results.sqlite')
                   if re.fullmatch(r'\d{4}-\d{2}-\d{2}', p.parent.name)]
    require(len(candidates) <= 1, 'Multiple primary study generations under ' + str(folder))
    return candidates[0] if candidates else None


def run(runs, traces, evidence, output):
    systems, saved, metadata, dataset_records = {}, {}, {}, {}
    for system in ('exomiser', 'lirical', 'phrank', 'phen2disease'):
        folder = runs / system
        path = primary_database(folder)
        if path is None:
            systems[system] = {'status': 'not_supplied'}
            continue
        folder = path.parent
        with closing(sqlite3.connect(path.resolve().as_uri() + '?mode=ro', uri=True)) as connection:
            require(connection.execute('PRAGMA integrity_check').fetchall() == [('ok',)], 'Corrupt exported results')
            connection.row_factory = sqlite3.Row
            rows = [dict(r) for r in connection.execute('SELECT * FROM results')]
            dataset_records[system] = {r['dataset_id']: json.loads(r['status'])
                                       for r in connection.execute('SELECT * FROM datasets')}
        saved[system] = {(r['patient_id'], r['dataset_id']): r for r in rows}
        require(len(saved[system]) == len(rows), 'Duplicate result key')
        meta = read_json(folder / 'patient_metadata.json')
        require(isinstance(meta, list), 'Unsupported patient metadata layout')
        metadata[system] = {r['patient_id']: r for r in meta}
        systems[system] = dict(status='export_read', result_database_sha256=sha(path),
            cells=len(rows), outcomes=dict(Counter(r['outcome'] for r in rows)),
            source_mechanism_status='not_established_by_ranks_alone')
    require(bool(saved), 'No exported result databases; run at least one diagnostic service first')
    for system in ('phrank', 'phen2disease'):
        if system in saved:
            systems[system]['provenance'] = fresh_provenance(system, saved[system], metadata[system],
                                                            dataset_records[system], evidence, output)
    comparisons, witnesses = [], []
    for system in ('exomiser', 'lirical'):
        for path in sorted((traces / system / 'attempts').glob('*/receipt.json')):
            receipt = read_json(path)
            require(receipt['status'] == 'native_return_validated', 'Unvalidated/failed trace: ' + str(path))
            require(system == receipt['system'] and system in saved, 'Trace lacks corresponding primary run')
            key = (receipt['patient_id'], receipt['dataset_id'])
            require(key in saved[system], 'Trace patient/release was not evaluated in primary run')
            result = saved[system][key]
            require(result['outcome'] in ('ranked', 'not_ranked'), 'Cannot certify agreement against a failed primary cell')
            require(receipt['input_sha256'] == json.loads(result['diagnostics'])['input_sha256'], 'Trace patient input changed')
            require(sha(path.parent / 'candidates.json') == receipt['candidates_sha256'], 'Changed captured candidates')
            candidates = read_json(path.parent / 'candidates.json')
            compare_rank(candidates, result)
            for identity in receipt['files'].values():
                unpack_checked(path.parent, identity)
            snapshot_path = safe_path(traces / system, receipt['snapshot_path'])
            require(sha(snapshot_path) == receipt['snapshot_sha256'], 'Changed snapshot receipt')
            snapshot = read_json(snapshot_path)
            require(snapshot['dataset_id'] == receipt['dataset_id'], 'Trace snapshot ID mismatch')
            primary_dataset = dataset_records[system][receipt['dataset_id']]
            primary_normalization = primary_dataset['provenance' if system == 'lirical' else 'conversion']
            primary_hashes = content_hashes(primary_normalization)
            require(bool(primary_hashes) and primary_hashes == content_hashes(snapshot['normalization']),
                    'Trace normalization/resource identities differ from primary run')
            for identity in snapshot['files'].values():
                unpack_checked(snapshot_path.parent, identity)
            if system == 'lirical':
                native = json.loads(unpack_checked(path.parent, receipt['files']['native-output']))
                require(native['analysisData'] == receipt['diagnostics']['native_inputs'], 'Captured native input mismatch')
                witnesses.extend(lirical_witnesses(receipt, native, snapshot, snapshot_path.parent,
                                                    metadata[system][receipt['patient_id']], result))
            comparisons.append(dict(system=system, patient_id=key[0], dataset_id=key[1],
                receipt_sha256=sha(path), primary_rank_and_credits_match=True))
    if comparisons:
        write_csv(output / 'fresh-trace-comparisons.csv', comparisons)
    if witnesses:
        write_csv(output / 'lirical-native-source-witnesses.csv', witnesses)
    report = dict(systems=systems, trace_replays_verified=len(comparisons),
        lirical_source_witness_rows=len(witnesses),
        lirical_exclusively_supported_rows=sum(w['exclusive_own_publication'] for w in witnesses),
        native_trace_coverage='Selected replays only; not a claim of complete cohort or mechanism coverage',
        exomiser_source_mechanism='Unresolved until authentic knowledge records are linked to scored native records and dated sources',
        missing_systems=[s for s, r in systems.items() if r['status'] == 'not_supplied'],
        new_native_runs=0)
    write_json(output / 'fresh-run-audit.json', report)
    return report
