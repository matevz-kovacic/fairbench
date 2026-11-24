"""Whole-cohort recorded-support accounting using LIRICAL's consumed files.

This classifies resource exposure, not per-patient native term use. The three
native examples are checked separately. No annotation is changed or removed.
"""
from collections import defaultdict
import csv
import gzip
import hashlib
import io
import json
import math
from pathlib import Path
import sqlite3
import sys
import numpy as np
import pandas as pd

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(ROOT / "audit-runtime"))
from source_audit.provenance import reference_set
from source_audit.fresh import content_hashes


def require(ok, message):
    if not ok: raise ValueError(message)


def sha(path):
    with path.open("rb") as f: return hashlib.file_digest(f, "sha256").hexdigest()


def unpack(folder, identity):
    p = folder / identity["stored_path"]
    require(sha(p) == identity["stored_sha256"], "Compressed input changed")
    data = gzip.decompress(p.read_bytes())
    require(hashlib.sha256(data).hexdigest() == identity["raw_sha256"], "Consumed input changed")
    require(len(data) == identity["raw_bytes"], "Input size changed")
    return data.decode("utf-8-sig")


def accounting(cases, column, audit):
    pubs = sorted(cases.publication.unique())
    codes = pd.Categorical(cases.publication, categories=pubs).codes
    counts = np.bincount(codes, minlength=len(pubs))
    draws = np.random.default_rng(20261111).integers(0, len(pubs), size=(10000, len(pubs)))
    denom = counts[draws].sum(axis=1)
    b = cases.baseline_top1.to_numpy(); f = cases.final_top1.to_numpy()
    total_final = np.bincount(codes, weights=f, minlength=len(pubs))[draws].sum(axis=1)
    total_change = 100 * np.bincount(codes, weights=f-b, minlength=len(pubs))[draws].sum(axis=1) / denom
    output, contribution_draws = [], []
    for category in sorted(cases[column].unique()):
        mask = cases[column].eq(category).to_numpy()
        cluster = lambda values: np.bincount(codes, weights=np.where(mask, values, 0), minlength=len(pubs))[draws].sum(axis=1)
        endpoint = 100 * cluster(f) / denom
        change = 100 * cluster(f-b) / denom
        share = np.divide(100 * cluster(f), total_final,
            out=np.full(len(total_final), np.nan), where=total_final!=0)
        contribution_draws.append(change)
        n = int(mask.sum()); before = math.fsum(b[mask]); after = math.fsum(f[mask])
        row = dict(audit=audit, grouping=column, category=category, patients=n,
            publications=int(cases.loc[mask, "publication"].nunique()),
            baseline_pct=100*before/n, final_pct=100*after/n,
            temporal_contribution_pp=100*(after-before)/len(cases),
            endpoint_contribution_pp=100*after/len(cases),
            endpoint_credit_share_pct=100*after/math.fsum(f) if math.fsum(f) else None,
            gained=int(((f-b)[mask] > 1e-12).sum()), lost=int(((f-b)[mask] < -1e-12).sum()),
            unchanged=int((np.abs((f-b)[mask]) <= 1e-12).sum()))
        for name, values in [("temporal",change),("endpoint",endpoint),("share",share)]:
            row[name+"_ci_low"], row[name+"_ci_high"] = np.percentile(values,[2.5,97.5])
        output.append(row)
    np.testing.assert_allclose(np.sum(contribution_draws,axis=0), total_change, atol=1e-10, rtol=0)
    return output, hashlib.sha256(draws.astype('<i8').tobytes()).hexdigest()


def main():
    output = HERE / "lirical"
    output.mkdir(exist_ok=True)
    pairfile = ROOT / "corrected-analysis/lirical/pairs.csv"
    pairs = pd.read_csv(pairfile, keep_default_na=False, float_precision="round_trip")
    require(len(pairs) == 1090 and pairs.patient_id.nunique() == 1090, "Corrected cohort changed")
    require(pairs.dataset_id_latest.eq("hg38_2026-09-03").all(), "Unexpected endpoint")
    snapshots = list((ROOT / "lirical-pilot-r1/traces/lirical/snapshots").glob("*/snapshot.json"))
    require(len(snapshots) == 1, "Ambiguous consumed snapshot")
    path = snapshots[0]; snapshot = json.loads(path.read_text())
    database = ROOT / "primary-comparison/lirical/results.sqlite"
    with sqlite3.connect(database.resolve().as_uri()+"?mode=ro", uri=True) as db:
        db.row_factory=sqlite3.Row
        status=json.loads(db.execute("SELECT status FROM datasets WHERE dataset_id=?",("hg38_2026-09-03",)).fetchone()[0])
        require(content_hashes(snapshot["normalization"]) == content_hashes(status["provenance"]), "Trace resource differs from primary resource")
        saved={r['patient_id']:dict(r) for r in db.execute("SELECT * FROM results WHERE dataset_id=?",("hg38_2026-09-03",))}
    # Date adjudication admitted cases absent from the original signed cohort.
    # Anchor them to their completed native correction run, not to a missing
    # primary cell and never to an imputed zero.
    correction_paths=list((ROOT/'lirical-date-corrections-r2/results').glob('*/results.sqlite'))
    require(len(correction_paths)==1,'Ambiguous correction archive')
    with sqlite3.connect(correction_paths[0].resolve().as_uri()+'?mode=ro',uri=True) as db:
        db.row_factory=sqlite3.Row
        correction_status=json.loads(db.execute('SELECT status FROM datasets WHERE dataset_id=?',('hg38_2026-09-03',)).fetchone()[0])
        require(content_hashes(correction_status['provenance'])==content_hashes(snapshot['normalization']), 'Corrected endpoint resources differ')
        for row in db.execute('SELECT * FROM results WHERE dataset_id=?',('hg38_2026-09-03',)):
            if row['patient_id'] in saved:
                for key in ['outcome','candidate_count','higher_score_count','tied_score_count','top1_credit']:
                    require(saved[row['patient_id']][key]==row[key],'Correction overlap differs')
            saved[row['patient_id']]=dict(row)
    text = unpack(path.parent, snapshot["files"]["mim2gene_medgen"])
    mapping=defaultdict(set)
    for row in csv.DictReader(io.StringIO(text), delimiter="\t"):
        if row['type']=='phenotype': mapping[row['GeneID']].add('OMIM:'+row['#MIM number'])
    hpo = unpack(path.parent, snapshot["files"]["phenotype.hpoa"])
    assertions, raw_counts, rows_seen = {}, defaultdict(int), 0
    for row in csv.DictReader((line for line in io.StringIO(hpo) if not line.startswith('#')),delimiter='\t'):
        rows_seen+=1
        # Restrict to phenotype assertions. Inheritance/onset rows are not
        # silently counted as phenotype-score evidence. Zero frequencies remain.
        if row['qualifier'] or row['aspect']!='P': continue
        key=(row['database_id'],row['hpo_id'])
        assertions.setdefault(key,set()).update(reference_set(row['reference']))
        raw_counts[key]+=1
    disease_rows=defaultdict(list)
    for key, support in assertions.items(): disease_rows[key[0]].append((key[1],frozenset(support)))
    cases, witnesses = [], []
    for pair in pairs.to_dict('records'):
        pid=pair['patient_id']; publication=pair['publication_cluster']
        latest=json.loads(pair['diagnostics_latest']); prior=json.loads(pair['diagnostics_baseline'])
        require(latest['input_sha256']==prior['input_sha256'], 'Paired patient input changed')
        require(saved[pid]['outcome']==pair['outcome_latest'] and saved[pid]['top1_credit']==pair['top1_credit_latest'], 'Endpoint no longer matches native results')
        require(pair['outcome_baseline'] in ['ranked','not_ranked'] and pair['outcome_latest'] in ['ranked','not_ranked'], 'Failed outcome must not be zero')
        gene=str(latest['expected_gene']['entrez_id'])
        observed=set(latest['native_inputs']['observedPhenotypicFeatures'])
        excluded=set(latest['native_inputs']['excludedPhenotypicFeatures'])
        reported=set(filter(None,str(pair['disease_ids_latest']).split(';')))
        for audit, diseases in [('all_causal_gene_diseases',mapping[gene]),
                                ('reported_diseases_mapped_to_causal_gene',mapping[gene]&reported)]:
            profile=[(d,t,s) for d in sorted(diseases) for t,s in disease_rows[d]]
            own=[(d,t,s) for d,t,s in profile if s=={publication}]
            any_own=[(d,t,s) for d,t,s in profile if publication in s]
            n,k=len(profile),len(own)
            category=('no_mapped_disease' if not diseases else 'no_phenotype_assertions' if not n
                      else 'all_exclusive' if k==n else 'some_exclusive' if k else 'none_exclusive_recorded')
            presence=('unresolved_no_profile' if not profile else 'exclusive_support_present' if own
                      else 'mixed_support_only' if any_own else 'no_own_publication_recorded')
            direct_o=sum(t in observed for d,t,s in own);direct_e=sum(t in excluded for d,t,s in own)
            cases.append(dict(audit=audit,patient_id=pid,publication=publication,
                gene=latest['expected_gene']['symbol'],gene_id=gene,category=category,support_presence=presence,
                disease_ids=';'.join(sorted(diseases)),reported_disease_ids=';'.join(sorted(reported)),
                assertion_count=n,exclusive_own_assertions=k,any_own_support_assertions=len(any_own),
                unknown_support_assertions=sum('UNKNOWN' in s for d,t,s in profile),
                exclusive_observed_exact_matches=direct_o,exclusive_excluded_exact_matches=direct_e,
                baseline_top1=pair['top1_credit_baseline'],final_top1=pair['top1_credit_latest'],
                baseline_outcome=pair['outcome_baseline'],final_outcome=pair['outcome_latest'],
                input_sha256=latest['input_sha256']))
            if audit=='all_causal_gene_diseases':
                for disease,term,support in any_own:
                    witnesses.append(dict(patient_id=pid,publication=publication,gene_id=gene,
                        disease_id=disease,hpo_id=term,recorded_support=';'.join(sorted(support)),
                        exclusive=(support=={publication}),observed_query_exact=(term in observed),
                        excluded_query_exact=(term in excluded),raw_support_rows=raw_counts[disease,term]))
    cases=pd.DataFrame(cases);cases.to_csv(output/'cases.csv',index=False)
    pd.DataFrame(witnesses).to_csv(output/'recorded-support-witnesses.csv',index=False)
    summaries=[];draw_hashes={}
    for audit,frame in cases.groupby('audit'):
        for column in ['category','support_presence']:
            rows,draw_hash=accounting(frame,column,audit); summaries.extend(rows);draw_hashes[audit]=draw_hash
    pd.DataFrame(summaries).to_csv(output/'summary.csv',index=False)
    report=dict(status='completed',patients=len(pairs),publications=pairs.publication_cluster.nunique(),
        historical_pct=100*pairs.top1_credit_baseline.mean(),final_pct=100*pairs.top1_credit_latest.mean(),
        temporal_increase_pp=100*(pairs.top1_credit_latest-pairs.top1_credit_baseline).mean(),
        hpoa_rows=rows_seen,unique_positive_phenotype_assertions=len(assertions),
        native_endpoint_outcomes_matched=len(pairs),bootstrap_replicates=10000,seed=20261111,draws_sha256=draw_hashes,
        source_hashes={name:v['raw_sha256'] for name,v in snapshot['files'].items()},
        pair_sha256=sha(pairfile),snapshot_sha256=sha(path),primary_database_sha256=sha(database),
        correction_database_sha256=sha(correction_paths[0]),
        code_sha256=sha(Path(__file__)),
        scope='Whole-cohort resource exposure and descriptive credit accounting. Three native term-use witnesses remain illustrative; native term use is not certified for every patient.',
        caveat='No exclusive citation is not proof of independent knowledge. No causal fraction of the gain is inferred.',
        new_ranker_runs=0,resource_interventions=0)
    (output/'verification.json').write_text(json.dumps(report,indent=2)+'\n')
    print(pd.DataFrame(summaries).query("audit=='all_causal_gene_diseases' and grouping=='category'")[
        ['category','patients','baseline_pct','final_pct','temporal_contribution_pp','temporal_ci_low','temporal_ci_high']].to_string(index=False))


if __name__=='__main__': main()
