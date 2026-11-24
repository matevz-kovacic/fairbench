"""
Unit: original_benchmarks.lirical.reporting.export
Layer: Adapter
Purpose: Write an editable manuscript package and the same values as HTML.
Contract: Atomic output, escaped HTML/LaTeX and full-precision supplementary CSV.
"""

import csv
import html

from common import files

from .document import interval, number


def write(directory, tables, manuscript):
    # Phase 1: Export machine-readable tables without rounding numerical values.
    for name, rows in tables.items():
        _csv(directory / (name + ".csv"), rows)

    # Phase 2: Export editable results, methods, limitations and captions.
    sections = [("Scope", [manuscript["scope"]]), *[(key.title(), manuscript[key]) for key in ("results", "methods", "limitations", "captions")]]
    _text(directory / "manuscript.txt", "\n\n".join(title + "\n" + "\n\n".join(values) for title, values in sections) + "\n")
    _latex(directory / "tables.tex", tables["primary"], manuscript)

    # Phase 3: Render a standalone readable report pointing to supporting evidence.
    _html(directory.parent / "report.html", tables, manuscript, sections)


def _csv(path, rows):
    with files.atomic_file(path) as temporary:
        with temporary.open("w", encoding="utf-8", newline="") as stream:
            if not rows:
                stream.write("no_rows\n")

                return

            writer = csv.DictWriter(stream, fieldnames=list(dict.fromkeys(key for row in rows for key in row)))
            writer.writeheader()
            writer.writerows(rows)


def _text(path, text):
    with files.atomic_file(path) as temporary:
        temporary.write_text(text, encoding="utf-8")


def _display(rows):
    return [{"Cohort": row["cohort"], "Top k": row["top_k"], "N": row["n"], "Publications": row["publication_clusters"],
             "Reference (%)": number(row["reference_percent"]), "Historical (%)": number(row["historical_percent"]),
             "Difference (pp)": number(row["difference_pp"], signed=True), "95% CI (pp)": interval(row)} for row in rows]


def _table(rows):
    if not rows:
        return "<p>No rows.</p>"

    headers = list(dict.fromkeys(key for row in rows for key in row))
    head = "".join("<th>" + html.escape(key) + "</th>" for key in headers)
    body = "".join("<tr>" + "".join("<td>" + html.escape(str(row.get(key)) if row.get(key) is not None else "NA")
                                  + "</td>" for key in headers) + "</tr>" for row in rows)

    return "<div class='scroll'><table><thead><tr>" + head + "</tr></thead><tbody>" + body + "</tbody></table></div>"


def _html(path, tables, manuscript, sections):
    text = "<!doctype html><html lang='en'><head><meta charset='utf-8'><title>Original LIRICAL reconstruction</title>"
    text += "<style>body{font:16px/1.5 system-ui;max-width:1250px;margin:2em auto;padding:1em;color:#20303e}table{border-collapse:collapse;font-size:14px}th,td{padding:.5em;text-align:left;border-bottom:1px solid #ccd}th{background:#edf3f7}.scroll{overflow:auto}.scope{border:2px solid #856321;padding:1em}@media print{body{font-size:11pt;max-width:none;margin:0}.scroll{overflow:visible}tr{break-inside:avoid}}</style></head><body>"
    text += "<h1>Original LIRICAL benchmark reconstruction</h1><p class='scope'>" + html.escape(manuscript["scope"]) + "</p>"
    text += "<p>Successful finalization is certified by <a href='complete.json'>complete.json</a>. A missing marker means the run did not finish.</p>"
    text += "<p><a href='publication/manuscript.txt'>Editable manuscript text</a> Ã‚Â· <a href='publication/tables.tex'>LaTeX tables</a> Ã‚Â· <a href='publication/manifest.json'>Checksummed report manifest</a></p>"
    text += "<h2>Paired disease retrieval</h2>" + _table(_display(tables["primary"]))
    text += "<p>" + html.escape(manuscript["captions"][0]) + "</p><h2>Cohort accounting</h2>" + _table(tables["flow"])

    for title, paragraphs in sections[1:]:
        text += "<h2>" + html.escape(title) + "</h2>" + "".join("<p>" + html.escape(value) + "</p>" for value in paragraphs)

    text += "<h2>Supplementary tables</h2><ul>"

    for name in tables:
        text += "<li><a href='publication/" + name + ".csv'>" + name + ".csv</a></li>"

    text += "</ul><p><a href='publication/publication-evidence.zip'>Raw publication metadata</a> Ã‚Â· <a href='publication/artifact-receipts.json'>Downloaded artifact identities</a> Ã‚Â· <a href='plan.json'>Frozen plan</a> Ã‚Â· <a href='measurements.jsonl'>Complete measurements</a> Ã‚Â· <a href='implementation.zip'>Frozen implementation</a></p></body></html>"
    _text(path, text)


def _latex(path, rows, manuscript):
    columns = ("Cohort", "Top k", "N", "Reference (%)", "Historical (%)", "Difference (pp)", "95% CI (pp)")
    lines = ["% " + manuscript["scope"], r"\begin{table}[htbp]", r"\centering\small",
             r"\caption{" + _escape(manuscript["captions"][0] + " " + manuscript["scope"]) + "}",
             r"\begin{tabular}{lrrp{1.8cm}p{1.8cm}rp{3.0cm}}", r"\hline",
             " & ".join(_escape(key) for key in columns) + r" \\", r"\hline"]

    for row in _display(rows):
        if row["95% CI (pp)"].startswith("NA:"):
            row["95% CI (pp)"] = "NA"

        lines.append(" & ".join(_escape(str(row[key])) for key in columns) + r" \\")

    lines.extend([r"\hline", r"\end{tabular}", r"\end{table}"])
    _text(path, "\n".join(lines) + "\n")


def _escape(text):
    mapping = {"\\": r"\textbackslash{}", "_": r"\_", "%": r"\%", "&": r"\&", "#": r"\#", "$": r"\$",
               "{": r"\{", "}": r"\}", "~": r"\textasciitilde{}", "^": r"\textasciicircum{}"}

    return "".join(mapping.get(value, value) for value in text)
