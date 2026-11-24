"""Publish paired estimates, patient decisions and a readable audit trail."""

import csv
from html import escape

from common import files


def summarize(records):
    if not records or len({row["patient_id"] for row in records}) != len(records):
        raise ValueError("Paired analysis requires a nonempty set of unique original cases")

    results = []

    for k in (1, 3, 5, 10):
        original = [row["original_rank"] is not None and row["original_rank"] <= k for row in records]
        historical = [row["fairbench_rank"] is not None and row["fairbench_rank"] <= k for row in records]
        successes, fair_successes = sum(original), sum(historical)
        results.append({"top_k": k, "cases": len(records), "original_successes": successes,
                        "fairbench_successes": fair_successes, "original_accuracy_percent": 100 * successes / len(records),
                        "fairbench_accuracy_percent": 100 * fair_successes / len(records),
                        "inflation_percentage_points": 100 * (successes - fair_successes) / len(records),
                        "later_knowledge_gain": sum(a and not b for a, b in zip(original, historical)),
                        "later_knowledge_loss": sum(b and not a for a, b in zip(original, historical))})

    return results


def run(study, plan, records, original):
    if len(records) != plan["eligible_cases"]:
        raise ValueError("Historical execution did not complete every eligible case")

    paired = summarize(records)
    summary = {"scope": "original_case_subset_paired_historical_snapshot_comparison", "dry_run": study.dry_run,
               "original_case_files": plan["original_case_files"], "selected_cases": plan["selected_cases"],
               "paired_cases": len(records), "excluded_cases": plan["selected_cases"] - len(records),
               "exclusions": plan["exclusions"], "paired_accuracy": paired,
               "causal_gene_absent_historically": sum(row["fairbench_causal_gene_absent"] for row in records),
               "date_policy": plan["date_policy"], "date_limitation": plan["date_limitation"],
               "selection_policy": plan["selection_policy"],
               "original_complete_sha256": original["complete_sha256"],
               "interpretation": "Paired subset estimate, not a correction to the full published cohort. Historical snapshots can differ from the later state through corrections and removals as well as additions.",
               "provenance_limit": "Release availability bounds and acquired file hashes are recorded; no exhaustive item-level publication provenance or historical byte-identity certification is claimed."}
    files.write_json(study.directory / "summary.json", summary)
    publication = study.directory / "publication"
    _table(publication / "accuracy.tsv", paired)
    _table(publication / "patients.tsv", [{key: value for key, value in row.items() if key != "causal_genes"} for row in records])
    _table(publication / "eligibility.tsv", plan["decisions"])

    rows = "".join("<tr>" + "".join("<td>" + escape(str(value)) + "</td>" for value in (
        row["top_k"], row["cases"], f'{row["original_accuracy_percent"]:.3f}',
        f'{row["fairbench_accuracy_percent"]:.3f}', f'{row["inflation_percentage_points"]:.3f}')) + "</tr>" for row in paired)
    html = """<!doctype html><html lang="en"><meta charset="utf-8">
<title>Exomiser original-cohort Fairbench comparison</title>
<style>body{font:17px/1.55 system-ui;max-width:1050px;margin:3rem auto;padding:0 1rem;color:#192b3b}
td,th{padding:.5rem 1rem;border-bottom:1px solid #ccd7df;text-align:left}a{color:#145ba0}</style>
<h1>Exomiser: original versus historical knowledge</h1>"""
    html += "<p>" + ("Two-case software validation; not a cohort estimate. " if study.dry_run else "")
    html += escape(f'{len(records)} original case files were compared using Exomiser 14.0.2, unchanged inputs and the original phenotype-only preset.') + "</p>"
    html += "<p>Every included case first matched all deposited gene scores and ranks. Historical data were converted with the main experiment's existing normalization modules, bound to this original executable. Scores are rounded to four decimal places and ties receive their worst rank, matching the original PhEval endpoint. Missing causal genes count as failures.</p>"
    html += "<table><tr><th>Top-k</th><th>Cases</th><th>Original (%)</th><th>Fairbench (%)</th><th>Difference (pp)</th></tr>" + rows + "</table>"
    html += "<p>" + escape(summary["interpretation"]) + "</p><p>" + escape(summary["date_limitation"]) + " " + escape(summary["provenance_limit"]) + "</p>"
    html += "<p>The historical arm selects both hg19 and phenotype releases strictly before the cited publication interval. No current gene table or later patient phenotype mapping is substituted. The fixed executable may contain information embedded in its code; this experiment changes its supplied databases and does not claim a complete temporal audit of all executable contents.</p>"
    html += '<p><a href="publication/accuracy.tsv">Accuracy table</a> · <a href="publication/patients.tsv">Paired cases</a> · <a href="publication/eligibility.tsv">All inclusion decisions</a> · <a href="plan.json">Frozen plan</a> · <a href="../report.html">Original reproduction</a></p></html>'

    with files.atomic_file(study.directory / "report.html") as temporary:
        temporary.write_text(html, encoding="utf-8")


def _table(path, rows):
    if not rows:
        raise ValueError("Cannot publish an empty measurement table: " + str(path))

    with files.atomic_file(path) as temporary:
        with temporary.open("w", encoding="utf-8", newline="") as stream:
            writer = csv.DictWriter(stream, fieldnames=list(rows[0]), delimiter="\t", lineterminator="\n")
            writer.writeheader()
            writer.writerows(rows)
