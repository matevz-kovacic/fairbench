"""Layer 2: manuscript displays of the sealed Phrank source-removal execution.

Writes two LaTeX tables and one file of LaTeX macros from the execution's own
verified outputs, so that no figure of the removal is typed by hand:

  table-removal.tex             untreated final, after removal and the decrease
                                with its interval, Top-1/3/10, for all accepted
                                patients and for the matched temporal cohort
  table-removal-directions.tex  the paired directions (historical and removal,
                                each relative to the untreated final credit),
                                Top-1/3/10, every cell and both margins
  removal-values.tex            one macro per number the text may carry
  removal-displays.json         what was read (with SHA-256), what was written
                                (with SHA-256), and every macro with its value

  python -I removal_displays.py EXECUTION OUTPUT

  EXECUTION  the execution directory of the sealed run (holds output/,
             verification/, tables/)
  OUTPUT     a new or empty directory

It computes nothing new: every value is copied from removal-summary.csv, the
three paired-directions tables, removal-tables.json, the verification record
or the execution record, after checking that these files are the ones their
own records name and that the execution was sealed, complete and verified.
The only arithmetic is the margins of the direction tables and the number of
catalogue rows (accepted plus excluded patients), each checked against a
recorded value. Percentages are printed with two decimals; the macros also
exist with one decimal (suffix Short).
"""
import csv
import hashlib
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

SCOPES = (("store_wide", "Store", "All accepted patients"), ("temporal_cohort", "Cohort", "Matched temporal cohort"))
KS = ((1, "TopOne", "Top-1"), (3, "TopThree", "Top-3"), (10, "TopTen", "Top-10"))
ORDER = ("less", "same", "more")


def require(condition, message):
    if not condition:
        raise SystemExit(message)


def sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def whole(value):
    return "{:,}".format(int(value))


def main():
    execution, output = Path(sys.argv[1]), Path(sys.argv[2])
    require(not output.exists() or not any(output.iterdir()), "The output directory is not empty: %s" % output)
    output.mkdir(parents=True, exist_ok=True)
    paths = {name: execution / name for name in ("output/execution.json", "output/removal-freeze.json", "verification/removal-verification.json",
                                                 "verification/cases.csv", "tables/removal-tables.json", "tables/removal-summary.csv",
                                                 "tables/paired-directions-top1.csv", "tables/paired-directions-top3.csv",
                                                 "tables/paired-directions-top10.csv", "output/untreated/exclusions.csv")}
    record = json.loads(paths["output/execution.json"].read_text(encoding="utf-8"))
    freeze = json.loads(paths["output/removal-freeze.json"].read_text(encoding="utf-8"))
    verification = json.loads(paths["verification/removal-verification.json"].read_text(encoding="utf-8"))
    tables = json.loads(paths["tables/removal-tables.json"].read_text(encoding="utf-8"))
    # The inputs are the sealed, complete, verified execution's own files.
    require(record["status"] == "sealed_execution_complete" and record["mode"] == "sealed" and freeze["identity"]["mode"] == "sealed"
            and freeze["identity"]["scope"] is None, "Not a sealed, unbounded execution")
    require(len(record["gates"]) == 9 and all(gate["status"] == "passed" for gate in record["gates"].values()), "Not all gates passed")
    require(verification["status"] == "verified" and verification["sealed"] is True and verification["checks"]["credits"]["execution_errors"] == 0
            and verification["execution_sha256"] == sha(paths["output/execution.json"]), "The verification is not that of this execution")
    require(tables["status"] == "tables_written" and tables["sealed"] is True and tables["cases_sha256"] == verification["cases"]["sha256"]
            == sha(paths["verification/cases.csv"]), "The tables are not those of the verified case table")
    for name, digest in tables["files"].items():
        require(sha(execution / "tables" / name) == digest, "A table file is not the one its record names: " + name)

    with paths["tables/removal-summary.csv"].open(encoding="utf-8", newline="") as stream:
        summary = {(row["contrast"], row["scope"], int(row["top_k"])): row for row in csv.DictReader(stream)}
    directions = {}
    for k, _, _ in KS:
        with paths["tables/paired-directions-top%d.csv" % k].open(encoding="utf-8", newline="") as stream:
            rows = {row["historical_credit"]: row for row in csv.DictReader(stream)}
        require(set(rows) == set(ORDER), "Unexpected rows in the direction table of Top-%d" % k)
        directions[k] = {(history, removal): int(rows[history]["removal_" + removal]) for history in ORDER for removal in ORDER}
        for history in ORDER:
            require(sum(directions[k][(history, removal)] for removal in ORDER) == int(rows[history]["total"]), "A row of a direction table does not add up")
    with paths["output/untreated/exclusions.csv"].open(encoding="utf-8", newline="") as stream:
        excluded = sum(1 for _ in csv.DictReader(stream))

    patients = tables["patients"]
    macros, lines_removal, lines_directions = {}, [], []

    def macro(name, text):
        require(name.isalpha() and name not in macros, "Bad or repeated macro name: " + name)
        macros[name] = text

    lines_removal += [r"% Generated by removal_displays.py from the sealed Phrank source-removal execution; do not edit.",
                      r"\begin{tabular}{lrrr}", r"\toprule",
                      r" & \shortstack{Untreated\\final (\%)} & \shortstack{After\\removal (\%)} & \shortstack{Decrease, pp\\(95\% CI)} \\", r"\midrule"]
    for index, (scope, short, title) in enumerate(SCOPES):
        first = summary[("untreated_final_minus_removed", scope, 1)]
        require(int(first["patients"]) == patients[scope], "Patient counts of the summary and of the tables record differ: " + scope)
        macro("Removal%sPatients" % short, whole(first["patients"]))
        macro("Removal%sPublications" % short, whole(first["publications"]))
        if index:
            lines_removal.append(r"\addlinespace[0.8em]")
        lines_removal.append(r"\multicolumn{4}{l}{\textit{%s (%s patients; %s publications)}} \\" % (title, whole(first["patients"]), whole(first["publications"])))
        for k, name, label in KS:
            row = summary[("untreated_final_minus_removed", scope, k)]
            values = {"Untreated": float(row["untreated_final_percent"]), "Removed": float(row["removed_percent"]), "Decrease": float(row["difference_pp"]),
                      "DecreaseLow": float(row["ci_low_pp"]), "DecreaseHigh": float(row["ci_high_pp"])}
            require(abs(values["Untreated"] - values["Removed"] - values["Decrease"]) <= 1e-9 and values["DecreaseLow"] <= values["Decrease"] <= values["DecreaseHigh"],
                    "A summary row is inconsistent: %s Top-%d" % (scope, k))
            require(int(row["less_credit_under_alternative"]) + int(row["same_credit"]) + int(row["more_credit_under_alternative"]) == int(row["patients"]),
                    "Credit directions do not add up: %s Top-%d" % (scope, k))
            for quantity, value in values.items():
                macro("Removal%s%s%s" % (short, name, quantity), "%.2f" % value)
                macro("Removal%s%s%sShort" % (short, name, quantity), "%.1f" % value)
            for quantity, column in (("Less", "less_credit_under_alternative"), ("Same", "same_credit"), ("More", "more_credit_under_alternative")):
                macro("Removal%s%s%s" % (short, name, quantity), whole(row[column]))
            lines_removal.append(r"%s & %.2f & %.2f & %.2f (%.2f--%.2f) \\" % (label, values["Untreated"], values["Removed"], values["Decrease"],
                                                                              values["DecreaseLow"], values["DecreaseHigh"]))
        classes = tables["audit_classes"]["all_patients" if scope == "store_wide" else "temporal_cohort"]
        require(sum(classes.values()) == patients[scope], "Audit classes do not add up to the patients: " + scope)
        macro("Removal%sClassAllExclusive" % short, whole(classes["all_exclusive"]))
        macro("Removal%sClassSomeExclusive" % short, whole(classes["some_exclusive"]))
        macro("Removal%sClassNoExclusive" % short, whole(classes["none_exclusive"]))
        macro("Removal%sNoAssociation" % short, whole(classes["gene_absent"]))
        macro("Removal%sCandidateLost" % short, whole(tables["causal_gene_no_longer_a_candidate_after_removal"][scope]))
    lines_removal += [r"\bottomrule", r"\end{tabular}"]

    lines_directions += [r"% Generated by removal_displays.py from the sealed Phrank source-removal execution; do not edit.",
                         r"% Rows: credit at the historical baseline relative to the untreated final credit.",
                         r"% Columns: credit after removal relative to the untreated final credit. Matched temporal cohort.",
                         r"\begin{tabular}{lrrrr}", r"\toprule", r" & \multicolumn{3}{c}{Credit after removal} & \\", r"\cmidrule(lr){2-4}",
                         r"Credit at the historical baseline & Less & Same & More & Total \\", r"\midrule"]
    cohort = patients["temporal_cohort"]
    for index, (k, name, label) in enumerate(KS):
        grid = directions[k]
        removal = summary[("untreated_final_minus_removed", "temporal_cohort", k)]
        history = summary[("untreated_final_minus_historical", "temporal_cohort", k)]
        columns = {key: sum(grid[(row, key)] for row in ORDER) for key in ORDER}
        rows = {key: sum(grid[(key, column)] for column in ORDER) for key in ORDER}
        # The margins are the two contrasts' own counts of less, same and more credit.
        for key, column in (("less", "less_credit_under_alternative"), ("same", "same_credit"), ("more", "more_credit_under_alternative")):
            require(columns[key] == int(removal[column]) and rows[key] == int(history[column]), "A margin differs from the summary: Top-%d %s" % (k, key))
        require(sum(columns.values()) == sum(rows.values()) == cohort, "A direction table does not add up to the cohort: Top-%d" % k)
        if index:
            lines_directions.append(r"\addlinespace[0.8em]")
        lines_directions.append(r"\multicolumn{5}{l}{\textit{%s}} \\" % label)
        for row in ORDER:
            lines_directions.append(r"%s & %s & %s & %s & %s \\" % (row.capitalize(), *(whole(grid[(row, column)]) for column in ORDER), whole(rows[row])))
            for column in ORDER:
                macro("RemovalDir%sHist%sRem%s" % (name, row.capitalize(), column.capitalize()), whole(grid[(row, column)]))
        lines_directions.append(r"Total & %s & %s & %s & %s \\" % (*(whole(columns[column]) for column in ORDER), whole(cohort)))
    lines_directions += [r"\bottomrule", r"\end{tabular}"]

    checks, counts = verification["checks"], record["summary"]
    require(checks["rows"]["publications"] == counts["publications"] == tables["models"]["rebuilt"]
            and checks["rows"]["publications_with_rows"] == counts["publications_with_gene_rows_removed"]
            and checks["rows"]["rows_removed_in_all"] == counts["gene_rows_removed"]
            and checks["models"]["changed"] == counts["models_changed"] == tables["models"]["changed"],
            "Execution, verification and tables records differ in their counts")
    require(checks["models"]["rows_removed_but_model_unchanged"] == counts["publications_with_gene_rows_removed"] - counts["models_changed"],
            "Publications that lost rows, changed models and unchanged models do not recombine")
    macro("RemovalPublicationModels", whole(counts["publications"]))
    macro("RemovalPublicationsLosingRows", whole(counts["publications_with_gene_rows_removed"]))
    macro("RemovalGeneRowsRemoved", whole(counts["gene_rows_removed"]))
    macro("RemovalAssertionsRemoved", whole(counts["assertions_removed"]))
    macro("RemovalModelsChanged", whole(counts["models_changed"]))
    macro("RemovalRowsLostModelUnchanged", whole(checks["models"]["rows_removed_but_model_unchanged"]))
    macro("RemovalCohortFractionalTopOne", whole(tables["temporal_cohort_patients_with_fractional_final_top1_credit"]))
    macro("RemovalCells", whole(checks["credits"]["cells"]))
    macro("RemovalRankedCellsRederived", whole(record["gates"]["scores_rederived"]["detail"]["ranked_cells"]))
    macro("RemovalImplementationFiles", whole(record["gates"]["implementation"]["detail"]["files"]))
    macro("RemovalUnchangedModelPatients", whole(checks["unchanged"]["patients_of_publications_with_the_published_model"]))
    macro("RemovalCatalogueExcluded", whole(excluded))
    macro("RemovalCatalogueRows", whole(patients["store_wide"] + excluded))

    values = [r"% Generated by removal_displays.py from the sealed Phrank source-removal execution; do not edit.",
              r"% Percentages have two decimals; the same macro with the suffix Short has one."]
    values += [r"\newcommand{\%s}{%s}" % item for item in macros.items()]
    written = {"table-removal.tex": lines_removal, "table-removal-directions.tex": lines_directions, "removal-values.tex": values}
    for name, lines in written.items():
        (output / name).write_text("\n".join(lines) + "\n", encoding="utf-8", newline="\n")
    receipt = {"status": "written", "generated_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
               "program_sha256": sha(Path(__file__)), "execution": {"status": record["status"], "mode": record["mode"], "frozen_utc": record["frozen_utc"],
               "completed_utc": record["completed_utc"], "freeze_sha256": record["freeze_sha256"]},
               "inputs": {name: sha(path) for name, path in sorted(paths.items())},
               "outputs": {name: sha(output / name) for name in written}, "macros": macros,
               "note": "Every value is copied from the inputs; nothing is recomputed except table margins and the catalogue row count."}
    (output / "removal-displays.json").write_text(json.dumps(receipt, indent=1) + "\n", encoding="utf-8", newline="\n")
    print(json.dumps({"status": "written", "macros": len(macros), "outputs": sorted(written)}))


if __name__ == "__main__":
    main()
