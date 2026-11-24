"""Read fresh native SQLite outputs without importing an author's result archive.

This adapter never scores a failed execution as zero, silently selects one of
several runs, or merges old and new implementation fingerprints. It operates
read-only on completed native stores and writes derived results separately.
"""
from __future__ import annotations

import argparse
from contextlib import closing
from datetime import date
import hashlib
import json
from pathlib import Path
import sqlite3
import tempfile

import numpy as np
import pandas as pd

SYSTEMS = ("exomiser", "lirical", "phrank", "phen2disease")
KS = (1, 3, 10)
DRAWS = 10000
SEED = 20261109


def require(value, message):
    if not value:
        raise ValueError(message)


def sha(path):
    with Path(path).open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def read_json(path):
    return json.loads(Path(path).read_text(encoding="utf-8"))


def save_json(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, indent=2, allow_nan=False) + "\n", encoding="utf-8", newline="\n")


def save_csv(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    frame = value if isinstance(value, pd.DataFrame) else pd.DataFrame(value)
    # Default repr preserves round-trip floats. Do not reintroduce %.12g.
    frame.to_csv(path, index=False, lineterminator="\n")


def canonical_date(value):
    require(isinstance(value, str) and date.fromisoformat(value).isoformat() == value,
            "Noncanonical date")
    return date.fromisoformat(value)


def cluster_label(publication):
    if publication.get("pmid"):
        return "PMID:" + str(publication["pmid"])
    if publication.get("doi"):
        return "DOI:" + publication["doi"].lower()
    raise ValueError("Missing source publication identifier")


def interval(values, clusters, label, *, draws=DRAWS, base_seed=SEED):
    """Original patient-weighted paired publication bootstrap and seed policy."""
    values = np.asarray(values, dtype=float)
    if values.ndim == 1:
        values = values[:, None]
    codes, keys = pd.factorize(np.asarray(clusters), sort=True)
    require(len(keys) > 1 and len(values) == len(codes) and np.all(codes >= 0)
            and np.isfinite(values).all(), "Invalid bootstrap population")
    require(type(draws) is int and draws > 0, "Invalid bootstrap draw count")
    sizes = np.bincount(codes)
    totals = np.zeros((len(keys), values.shape[1]))
    np.add.at(totals, codes, values)
    random = np.random.Generator(np.random.PCG64(
        base_seed + int.from_bytes(hashlib.sha256(label.encode()).digest()[:8], "big")))
    estimates = []
    for start in range(0, draws, 100):
        draw = random.integers(len(keys), size=(min(100, draws - start), len(keys)))
        estimates.append(totals[draw].sum(axis=1) / sizes[draw].sum(axis=1)[:, None] * 100)
    low, high = np.quantile(np.concatenate(estimates), [.025, .975], axis=0, method="linear")
    return low, high, len(keys)


def summarize(pairs, system, subset, *, draws=DRAWS):
    changes = np.column_stack([pairs[f"top{k}_credit_latest"] - pairs[f"top{k}_credit_baseline"] for k in KS])
    label = system + "\n" + "\n".join(sorted(pairs.patient_id))
    low, high, publications = interval(changes, pairs.publication_cluster, label, draws=draws)
    rows = []
    for i, k in enumerate(KS):
        before, after = pairs[f"top{k}_credit_baseline"], pairs[f"top{k}_credit_latest"]
        change = after - before
        rows.append(dict(system=system, subset=subset, stratum="all", evidence="all",
            top_k=k, n=len(pairs), publications=publications,
            baseline_percent=100 * before.mean(), later_percent=100 * after.mean(),
            difference_pp=100 * change.mean(), ci_low_pp=float(low[i]), ci_high_pp=float(high[i]),
            increased_credit=int((change > 1e-12).sum()), decreased_credit=int((change < -1e-12).sum()),
            unchanged_credit=int((abs(change) <= 1e-12).sum())))
    return rows


def read_native(directory, system):
    directory = Path(directory).resolve()
    names = ("results.sqlite", "manifest.json", "run.json", "patient_metadata.json")
    require(all((directory / n).is_file() for n in names), "Native run files missing")
    before = {n: sha(directory / n) for n in names}
    manifest, lifecycle = read_json(directory / "manifest.json"), read_json(directory / "run.json")
    require(manifest["status"] == "complete" and manifest["failed_cells"] == 0
            and manifest["pending_cells"] == 0 and lifecycle["complete"] is True,
            "Native execution is unfinished or failed; do not silently omit cells")
    freeze = manifest["freeze"]
    require(freeze["scope"] == {"patients": None, "snapshots": None},
            "A pilot/subset run cannot stand in for the main experiment")
    require(freeze["provenance"]["system"] == system, "Wrong system in native store")
    require(freeze["provenance"]["implementation"] == lifecycle["request"]["implementation"],
            "Lifecycle and measurement implementation identities disagree")
    database = directory / "results.sqlite"
    with closing(sqlite3.connect(database.as_uri() + "?mode=ro", uri=True)) as db:
        require(db.execute("PRAGMA integrity_check").fetchone() == ("ok",), "Corrupt native SQLite")
        frame = pd.read_sql_query("SELECT * FROM results ORDER BY patient_id,dataset_index", db)
        schedule = pd.read_sql_query("SELECT * FROM schedule ORDER BY patient_id,dataset_index", db)
        excluded = pd.read_sql_query("SELECT * FROM exclusions ORDER BY patient_id", db)
        datasets = pd.read_sql_query("SELECT * FROM datasets ORDER BY dataset_id", db)
    require(len(frame) > 0 and len(frame) == manifest["recorded_cells"], "Native row count mismatch")
    require(excluded.patient_id.is_unique, "Duplicate exclusion")
    active = schedule[~schedule.patient_id.isin(excluded.patient_id)]
    keys = ["patient_id", "dataset_id"]
    require(not frame.duplicated(keys).any() and not schedule.duplicated(keys).any(), "Repeated native cell")
    require(set(map(tuple, active[keys].values)) == set(map(tuple, frame[keys].values)),
            "Missing or unexpected native cell")
    joined = active.merge(frame, on=keys, validate="one_to_one", suffixes=("_planned", "_actual"))
    for column in set(schedule.columns) - set(keys):
        require(joined[column + "_planned"].equals(joined[column + "_actual"]),
                "Native cell differs from frozen schedule: " + column)
    require(not set(excluded.patient_id) & set(frame.patient_id), "Excluded patient still has results")
    require(len(frame) + len(schedule[schedule.patient_id.isin(excluded.patient_id)]) == freeze["planned_cells"],
            "Frozen schedule count differs")
    for row in frame.itertuples():
        require(row.outcome in ("ranked", "not_ranked"), "Failed outcome in scientific analysis")
        count = row.candidate_count
        require(pd.notna(count) and float(count).is_integer() and count >= 0, "Invalid candidate count")
        if row.outcome == "not_ranked":
            require(pd.isna(row.correct_gene_rank) and pd.isna(row.higher_score_count)
                    and row.tied_score_count == 0, "Invalid absent-gene outcome")
        else:
            h, t = row.higher_score_count, row.tied_score_count
            require(pd.notna(h) and pd.notna(t) and float(h).is_integer() and float(t).is_integer()
                    and h >= 0 and t > 0 and h + t <= count and row.correct_gene_rank == h + 1,
                    "Invalid native rank/tie group")
        for k in KS:
            expected = 0. if row.outcome == "not_ranked" else min(1., max(0., (k - row.higher_score_count) / row.tied_score_count))
            require(pd.notna(getattr(row, f"top{k}_credit")) and
                    abs(expected - getattr(row, f"top{k}_credit")) <= 1e-15, "Native rank/credit mismatch")
    metadata_rows = read_json(directory / "patient_metadata.json")
    metadata = {r["patient_id"]: r for r in metadata_rows}
    require(len(metadata) == len(metadata_rows) and set(frame.patient_id) <= metadata.keys(),
            "Missing/duplicate patient metadata")
    baseline = frame[frame.dataset_index.eq(0)].copy()
    require(baseline.patient_id.is_unique and set(baseline.patient_id) == set(frame.patient_id),
            "Missing or multiple patient baseline")
    final_date = frame.dataset_date.max()
    endpoint = frame[frame.dataset_date.eq(final_date)]
    require(endpoint.patient_id.is_unique and set(endpoint.patient_id) == set(baseline.patient_id)
            and endpoint.dataset_index.gt(0).all(), "Incomplete/mismatched final cohort")
    for pid, group in frame.groupby("patient_id", sort=True):
        diagnostics = [json.loads(value) for value in group.diagnostics]
        for field in ("expected_gene", "input_sha256"):
            if field == "input_sha256" and system not in ("exomiser", "lirical"):
                continue
            require(all(field in d for d in diagnostics), "Missing fixed patient identity: " + field)
            require(len({json.dumps(d[field], sort_keys=True) for d in diagnostics}) == 1,
                    "Patient input/truth changes across releases: " + field)
        require(list(group.dataset_index) == list(range(len(group))), "Skipped patient-relative resource state")
        require(list(group.dataset_date) == sorted(set(group.dataset_date)), "Non-increasing resource dates")
        pub = metadata[pid]["publication"]
        lower, upper = canonical_date(pub["lower"]), canonical_date(pub["upper"])
        first = canonical_date(group.dataset_date.iloc[0])
        require(first < lower <= upper < canonical_date(final_date), "Invalid temporal endpoints")
        if len(group) > 1:
            require(canonical_date(group.dataset_date.iloc[1]) >= upper, "Selected baseline was not latest eligible state")
        # Availability bounds determine selection; publication labels may be
        # imprecise and cannot be silently used as an exact elapsed-time axis.
        require(group.patient_publication_date.nunique() == 1, "Patient date changes during evaluation")
    baseline["publication_cluster"] = baseline.patient_id.map(lambda p: cluster_label(metadata[p]["publication"]))
    pairs = baseline.merge(endpoint, on="patient_id", suffixes=("_baseline", "_latest"), validate="one_to_one")
    for name in ("patient_publication_date", "disease_ids", "novelty_stratum", "novelty_basis", "novelty_evidence_id"):
        require(pairs[name + "_baseline"].equals(pairs[name + "_latest"]), "Patient identity changes: " + name)
    pairs["baseline_age_days"] = [
        (canonical_date(metadata[r.patient_id]["publication"]["lower"]) - canonical_date(r.dataset_date_baseline)).days
        for r in pairs.itertuples()]
    pairs["baseline_age_upper_days"] = [
        (canonical_date(metadata[r.patient_id]["publication"]["upper"]) - canonical_date(r.dataset_date_baseline)).days
        for r in pairs.itertuples()]
    pairs["later_lag_days"] = [
        (canonical_date(final_date) - canonical_date(metadata[r.patient_id]["publication"]["upper"])).days
        for r in pairs.itertuples()]
    identities = []
    for row in baseline.itertuples():
        truth = json.loads(row.diagnostics)["expected_gene"]
        identities.append(dict(patient_id=row.patient_id, gene=truth["hgnc_id"],
                               gene_symbol=truth["symbol"], entrez_id=str(truth["entrez_id"])))
    pairs = pairs.merge(pd.DataFrame(identities), on="patient_id", validate="one_to_one")
    require(before == {n: sha(directory / n) for n in names}, "Native files changed while reading")
    return pairs, frame, metadata, excluded, datasets, before


def supporting(pairs, frame, system, *, draws=DRAWS):
    estimates, presence, weighting, compatibility, events = [], [], [], [], []
    for days in (30, 90, 180):
        group = pairs[pairs.baseline_age_upper_days.le(days)]
        if group.publication_cluster.nunique() > 1:
            estimates.extend(summarize(group, system, f"baseline_within_{days}_days", draws=draws))
    b, f = pairs.outcome_baseline.eq("ranked"), pairs.outcome_latest.eq("ranked")
    for k in KS:
        change = pairs[f"top{k}_credit_latest"] - pairs[f"top{k}_credit_baseline"]
        contributions = []
        for group, mask in {"present_both": b & f, "appears_later": ~b & f,
                            "lost_later": b & ~f, "absent_both": ~b & ~f}.items():
            value = 100 * change[mask].sum() / len(pairs)
            contributions.append(value)
            presence.append(dict(system=system, stratum="all", top_k=k, group=group,
                cases=int(mask.sum()), denominator=len(pairs), contribution_pp=value,
                total_change_pp=100 * change.mean()))
        require(np.isclose(sum(contributions), 100 * change.mean(), atol=1e-10, rtol=0), "Nonadditive partition")
    for column in ("gene", "publication_cluster", "disease_ids_baseline"):
        sizes = pairs.groupby(column).size().sort_values(ascending=False)
        for k in KS:
            before, after = pairs.groupby(column)[f"top{k}_credit_baseline"].mean(), pairs.groupby(column)[f"top{k}_credit_latest"].mean()
            weighting.append(dict(system=system, equal_weight_unit=column, units=len(sizes), cases=len(pairs), top_k=k,
                baseline_percent=100 * before.mean(), endpoint_percent=100 * after.mean(), change_pp=100 * (after-before).mean(),
                largest_unit_cases=int(sizes.iloc[0]), top_ten_unit_case_share_percent=100*sizes.head(10).sum()/len(pairs)))
    terms = {}
    for row in frame.itertuples():
        diag = json.loads(row.diagnostics)
        checked = "unavailable_hpo_ids" in diag
        terms[(row.patient_id, row.dataset_id)] = (checked, len(diag.get("unavailable_hpo_ids", [])), len(diag.get("mapped_hpo_ids", {})))
    for row in pairs.itertuples():
        left, right = terms[(row.patient_id, row.dataset_id_baseline)], terms[(row.patient_id, row.dataset_id_latest)]
        known = left[0] and right[0]
        compatibility.append(dict(patient_id=row.patient_id, both_recorded=known,
            no_missing_terms_both=known and left[1] == right[1] == 0,
            no_missing_or_mapped_terms_both=known and left[1:] == right[1:] == (0, 0)))
    compatibility = pd.DataFrame(compatibility)
    for criterion in ("no_missing_terms_both", "no_missing_or_mapped_terms_both"):
        selected = pairs[pairs.patient_id.isin(compatibility.loc[compatibility[criterion], "patient_id"])]
        if selected.publication_cluster.nunique() > 1:
            estimates.extend(summarize(selected, system, criterion, draws=draws))
    for pid, group in frame.groupby("patient_id", sort=True):
        for event, mask in (("candidate_present", group.outcome.eq("ranked")),
                            ("positive_top1", group.top1_credit.gt(0)), ("full_top1", group.top1_credit.eq(1))):
            indices = np.flatnonzero(mask)
            index = int(indices[0]) if len(indices) else None
            events.append(dict(system=system, patient_id=pid, event=event,
                first_dataset=None if index is None else group.dataset_id.iloc[index],
                first_date=None if index is None else group.dataset_date.iloc[index],
                previous_date=None if index in (None, 0) else group.dataset_date.iloc[index-1],
                present_at_baseline=index == 0, later_reversal=bool(index is not None and (~mask.iloc[index:]).any())))
    return {"sensitivity-estimates": estimates, "presence-contributions": presence,
            "balanced-weighting": weighting, "phenotype-compatibility": compatibility, "observed-transitions": events}


def run(root, output, *, draws=DRAWS):
    root, output = Path(root).resolve(), Path(output).resolve()
    require(not output.is_relative_to(root) and not root.is_relative_to(output), "Analysis output overlaps native root")
    sources, pairs, frames, summaries, flow = {}, {}, {}, [], []
    for system in SYSTEMS:
        # Explicit per-system root; ambiguity is an error rather than selection
        # by mtime, which could accidentally mix a pilot and final run.
        candidates = list((root/system).glob("*/results.sqlite"))
        require(len(candidates) == 1, "Expected exactly one native run for " + system)
        directory = candidates[0].parent
        pair, records, metadata, excluded, datasets, identities = read_native(directory, system)
        pairs[system], frames[system] = pair, records
        sources[system] = dict(directory=str(directory), files=identities)
        out = output/system
        save_csv(out/"pairs.csv", pair)
        save_csv(out/"records.csv", records)
        save_csv(out/"exclusions.csv", excluded)
        save_csv(out/"dataset-receipts.csv", datasets)
        save_json(out/"patient_metadata.json", list(metadata.values()))
        summaries.extend(summarize(pair, system, "system_eligible", draws=draws))
        flow.append(dict(system=system, eligible_cases=len(pair), excluded_cases=len(excluded),
            source_cases=len(pair)+len(excluded), publications=int(pair.publication_cluster.nunique()),
            evaluations=len(records), snapshots=int(records.dataset_id.nunique()),
            earliest_snapshot=records.dataset_date.min(), latest_snapshot=records.dataset_date.max(),
            baseline_age_median_days=float(pair.baseline_age_days.median()), baseline_age_max_days=int(pair.baseline_age_days.max())))
        for name, values in supporting(pair, records, system, draws=draws).items():
            save_csv(out/"supporting"/(name+".csv"), values)
    shared = set.intersection(*(set(p.patient_id) for p in pairs.values()))
    require(shared, "No shared cohort")
    for system, pair in pairs.items():
        summaries.extend(summarize(pair[pair.patient_id.isin(shared)], system, "shared", draws=draws))
    save_csv(output/"main-summary.csv", summaries)
    save_csv(output/"cohort-flow.csv", flow)
    save_json(output/"shared-patients.json", sorted(shared))
    outputs = {p.relative_to(output).as_posix(): sha(p) for p in sorted(output.rglob("*"))
               if p.is_file() and p.name != "fresh-analysis-verification.json"}
    report = dict(schema=1, status="passed", scope="Fresh main pairs, shared cohorts and specified supporting analyses; source proofs and reassessments are separate",
                  input_files=sources, code_sha256=sha(Path(__file__)), outputs=outputs,
                  bootstrap=dict(draws=draws, generator="PCG64", base_seed=SEED, cluster="publication", quantiles="linear"),
                  full_manuscript_reproduced=False)
    save_json(output/"fresh-analysis-verification.json", report)
    return report


def verify(root, output):
    """Recalculate derived files, rather than accept a self-reported success."""
    root, output = Path(root).resolve(), Path(output).resolve()
    recorded = read_json(output/"fresh-analysis-verification.json")
    require(recorded["status"] == "passed" and recorded["code_sha256"] == sha(Path(__file__)),
            "Analysis receipt belongs to a different implementation")
    expected = recorded["outputs"]
    actual = {p.relative_to(output).as_posix() for p in output.rglob("*")
              if p.is_file() and p.name != "fresh-analysis-verification.json"}
    require(actual == set(expected), "Derived output coverage differs")
    for name, identity in expected.items():
        path = output/name
        require(path.resolve().is_relative_to(output) and sha(path) == identity,
                "Changed analysis output: " + name)
    # Verification has its own temporary output owner. It cannot repair the
    # inspected result or update its receipt to make a discrepancy disappear.
    with tempfile.TemporaryDirectory(prefix="fairbench-verify-") as folder:
        replay = run(root, Path(folder)/"derived", draws=recorded["bootstrap"]["draws"])
        require(replay == recorded, "Fresh native-result recalculation disagrees")
    return dict(status="passed", scope=recorded["scope"], derived_files=len(expected),
                all_recalculated=True, full_manuscript_reproduced=False)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--native-root", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--verify", action="store_true")
    args = parser.parse_args(argv)
    report = verify(args.native_root, args.output) if args.verify else run(args.native_root, args.output)
    print(json.dumps({k: report[k] for k in ("status", "scope", "full_manuscript_reproduced")}))


if __name__ == "__main__":
    main()
