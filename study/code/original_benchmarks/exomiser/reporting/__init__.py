"""
Unit: original_benchmarks.exomiser.reporting
Layer: Subsystem
Purpose: Publish manuscript tables, readable findings and independent evidence.
Contract: Separate released-output counts from the native replay denominator.
          Never label source-date coverage as measured contamination or fair accuracy.
"""

from collections import Counter
import csv
from html import escape
import json
import zipfile
from pathlib import Path

from common import files

from original_benchmarks import metrics as scoring, reports
from ..models import Resource
from . import analysis


def run(resources, results, settings, study):
    # Phase 1: Preserve the authors' inputs and output evidence before finalization.
    study.reporter.update("reporting", stage="publication tables and reproduction evidence")
    _evidence(resources, settings, study)

    # Phase 2: Calculate and render exclusively from retained result files.
    reports.provenance(results.directory, "exomiser")
    render(results.directory)


def regenerate(directory):
    directory = Path(directory).resolve()
    reports.refresh(directory, "exomiser", render)

    return Resource(directory, directory / "summary.json")


def render(directory):
    """Refresh the reproduction audit without another native Exomiser execution."""
    summary = files.read_json(directory / "summary.json")
    reference = files.read_json(directory / "reference.json")
    plan = files.read_json(directory / "plan.json")
    coverage = plan["coverage"]
    comparisons = [json.loads(line) for line in (directory / "native-comparisons.jsonl").read_text(encoding="utf-8").splitlines() if line]
    root = directory
    metrics = analysis.calculate(reference, comparisons)

    directory = root / "publication"
    files.write_json(directory / "scoring-policy.json", scoring.policy("exomiser"))
    _csv(directory / "accuracy.csv", metrics)
    _csv(directory / "published_case_ranks.csv", reference["rows"])
    _csv(directory / "historical_coverage.csv", coverage)
    _csv(directory / "native_case_ranks.csv", [{key: row[key] for key in ("patient_id", "published_rank", "native_rank", "published_candidates",
                                                                       "native_candidates", "mismatch_count", "all_gene_scores_and_ranks_match")} for row in comparisons])
    counts = dict(sorted(Counter(row["metadata_status"] for row in coverage).items()))
    summary.update(source_date_screening=counts, first_case_dates_individually_verified=0, historical_pair_eligible=0)
    files.write_json(directory / "summary.json", summary)

    # State the unchanged original scoring rules and the audit scope.
    methods = ("The PhEval 2025 phenotype-only Exomiser arm was reconstructed using the authors' deposited input files, "
               "Exomiser 14.0.2 and complete phenotype and hg19 database release 2406. The native phenotype-only preset was used. "
               "Combined scores were rounded to four decimals before assigning descending worst-tie ranks, following "
               "pheval-exomiser 0.2.7. The causal gene matched either the original gene identifier or symbol, following PhEval 0.4.7. "
               "All deposited outputs were counted; the native replay population is stated separately alongside its paired deposited ranks. "
               "Exact score, rank or candidate-set discrepancies were retained as reproduction findings, without changing "
               "inputs or relaxing comparisons. They do not terminate the audit; native execution and malformed-output errors still do. "
               "Complete gene-level differences are retained for every discrepant case. Counts refer to case files, "
               "not necessarily unique people. Historical access checks use documented availability bounds strictly before both "
               "endpoints of the cited publication date interval. These dates are not certified first-individual-publication dates. "
               "Historical byte identity, compatibility and paired temporal effects have not been validated by this reproduction.\n")
    _text(directory / "methods.txt", methods)
    _text(directory / "results.txt", _results(summary))

    # Phase 3: Write a self-contained readable report and content-addressed output manifest.
    _html(root / "report.html", summary, metrics, counts)
    manifest = {path.name: _identity(path, root) for path in sorted(directory.iterdir()) if path.is_file() and path.name != "manifest.json"}
    manifest["evidence.zip"] = _identity(root / "evidence.zip", root)
    manifest["report.html"] = _identity(root / "report.html", root)
    manifest["native-comparisons.jsonl"] = _identity(root / "native-comparisons.jsonl", root)
    manifest["sources"] = [_identity(root / name, root) for name in
                           ("summary.json", "reference.json", "plan.json", "native-comparisons.jsonl", "implementation.zip")]

    for path in sorted((root / "native-mismatches").glob("*")):
        if path.is_file():
            manifest[path.relative_to(root).as_posix()] = _identity(path, root)

    files.write_json(directory / "manifest.json", manifest)


def _results(summary):
    counts = summary["published"]
    endpoints = ", ".join(f"Top-{k}: {counts['top_k'][str(k)]}/{counts['total']} ({100 * counts['top_k'][str(k)] / counts['total']:.2f}%)"
                          for k in (1, 3, 10))

    matched, mismatched = summary["matched_native_cases"], summary["mismatched_native_cases"]
    outcome = ("All replayed gene scores and ranks agree with the deposit." if not mismatched
               else "Exact reproduction was not established for the discrepant cases; their cause remains unresolved.")

    return (f"Recalculation of deposited original gene rankings reproduced the published counts: {endpoints}. "
            f"Native Exomiser replay matched every scored gene row for {matched}/{summary['native_cases']} selected case files; "
            f"{mismatched} case files had score, rank or candidate-set discrepancies. {outcome} "
            "Historical coverage remains provisional pending individual first-publication verification, historical byte provenance "
            "and compatibility validation. No contamination effect is estimated by this run.\n")


def _evidence(resources, settings, study):
    destination = study.directory / "evidence.zip"

    with files.atomic_file(destination) as temporary:
        with zipfile.ZipFile(temporary, "w", compression=zipfile.ZIP_DEFLATED) as archive:
            for folder in (resources.patients.directory, resources.reference.directory / "rankings"):
                for path in sorted(folder.rglob("*")):
                    if path.is_file() and not path.name.endswith(".tmp"):
                        archive.write(path, path.relative_to(settings.directories.system).as_posix())

            for path in sorted((settings.directories.system / "downloads").glob("*.json")):
                archive.write(path, path.relative_to(settings.directories.system).as_posix())


def _csv(path, rows):
    with files.atomic_file(path) as temporary:
        with temporary.open("w", encoding="utf-8", newline="") as stream:
            writer = csv.DictWriter(stream, fieldnames=list(rows[0]))
            writer.writeheader()
            writer.writerows(rows)


def _text(path, content):
    with files.atomic_file(path) as temporary:
        temporary.write_text(content, encoding="utf-8")


def _html(path, summary, metrics, counts):
    rows = "".join(f"<tr><td>{escape(row['population'])}</td><td>Top-{row['k']}</td><td>{row['successes']}/{row['total']}</td>"
                   f"<td>{row['accuracy_percent']:.2f}%</td></tr>" for row in metrics)
    coverage = "".join(f"<tr><td>{escape(status)}</td><td>{count}</td></tr>" for status, count in counts.items())
    outcome = ("All replayed gene scores and ranks matched." if summary["all_replayed_genes_match"]
               else f"Audit completed with {summary['mismatched_native_cases']} reproduction discrepancies. Exact reproduction is not certified.")
    content = f"""<!doctype html>
<html lang="en"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Original Exomiser benchmark reproduction</title>
<style>body{{font:17px/1.6 system-ui;max-width:1000px;margin:40px auto;padding:0 24px;color:#182334}}
table{{border-collapse:collapse;width:100%}}th,td{{padding:8px;border-bottom:1px solid #ccd4dd;text-align:left}}
.notice{{background:#fff4d7;padding:15px}}a{{color:#165e9c}}</style>
<h1>Exomiser: original PhEval benchmark reproduction</h1>
<p class="notice"><strong>{escape(outcome)}</strong></p>
<p>{escape(_results(summary))}</p>
<p>Two-patient validation mode: <strong>{summary['dry_run']}</strong>.
Native replay covers the complete original cohort: <strong>{summary['native_replay_is_full_cohort']}</strong>.</p>
<h2>Original accuracy</h2><table><tr><th>Population</th><th>Endpoint</th><th>Successes / cases</th><th>Accuracy</th></tr>{rows}</table>
<h2>Historical coverage</h2><p class="notice">Historical accuracy comparisons are pending. Source-publication dates are not
verified first-case dates. Archive availability bounds do not certify exact release dates, original byte identity or native compatibility.</p>
<table><tr><th>Source-date screening status</th><th>Case files</th></tr>{coverage}</table>
<p>Known re-reported cases retain their original published ranks but are flagged in the date screen. No subset is labelled
temporally eligible until individual dating and whole historical inputs are verified.</p>
<h2>Evidence and manuscript files</h2><p><a href="publication/accuracy.csv">Accuracy table</a> ·
<a href="publication/historical_coverage.csv">Individual date decisions</a> ·
<a href="native-comparisons.jsonl">All native comparison checks</a> ·
<a href="publication/native_case_ranks.csv">Paired deposited and replayed ranks</a> ·
<a href="publication/methods.txt">Methods</a> · <a href="publication/results.txt">Results prose</a> ·
<a href="publication/manifest.json">File hashes</a> · <a href="evidence.zip">Original supporting evidence</a> ·
<a href="implementation.zip">Executed implementation</a></p>
<p>Original sources: <a href="https://doi.org/10.1186/s12859-025-06105-4">PhEval paper</a>,
<a href="https://zenodo.org/records/14679713">author deposit</a>,
<a href="https://github.com/monarch-initiative/pheval-paper/blob/main/src/tools/exomiser.mk">author execution recipe</a>.</p></html>"""
    _text(path, content)


def _identity(path, root):
    return {"path": path.relative_to(root).as_posix(), "sha256": files.digest(path), "bytes": path.stat().st_size}
