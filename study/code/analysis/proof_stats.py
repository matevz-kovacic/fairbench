"""Unchanged publication-cluster accounting kernel from the reviewed analysis."""
import hashlib
import math
import numpy as np
import pandas as pd

SOURCE_SHA256 = '74ee83c6e1684eafb52e58e59d0a9f87cf27cdacdb228434f6079864ec437794'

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
