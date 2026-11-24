"""Independent verification of a Phrank source-removal execution.

Runs in the source-proof image of the temporal run, without network, with
this directory mounted read-only. It scores nothing. It reads the execution's
records, the two original annotation files and the temporal run's Phrank
store, all read-only, and writes removal-verification.json and cases.csv.

The execution used the preserved filter, the arm's normalizer and native
Phrank. This step uses none of them. Its reference is the release's own
provenance audit (source_audit.provenance), which decides for every
gene-phenotype row of the final release whether exactly one publication
supports it. The checks:

  records     freeze, execution record and both stores are complete, intact
              and belong together; the code beside this file is the code the
              freeze names
  inputs      the annotation files are the ones the freeze names
  rows        for every publication, the gene-phenotype rows the filter
              removed are exactly the rows the audit attributes to that
              publication alone
  models      Phrank consumes the distinct (term, gene) pairs of the release.
              That file is rebuilt here from the audit's table, for the
              published release and, for every publication, for the release
              without the rows attributed to that publication alone. Each
              rebuilt file must have the SHA-256 the execution recorded for
              the file Phrank was given. A removed row whose pair another row
              still carries leaves the model as it was; whether a model
              changed is therefore decided here, not taken from the record
  classes     for every patient, the audit's class of the causal gene agrees
              with what happened to it: never a candidate if the gene has no
              row; no longer a candidate after removal if and only if every
              row of the gene belonged to the patient's publication alone
  unchanged   where the rebuilt model of a publication is the published one,
              the two conditions give the same cell
  credits     every stored credit follows from the stored counts by the
              stated rule, as an exact fraction; no execution error is present
  temporal    the untreated cells equal the temporal run's final-state cells

A check that does not hold stops the program; nothing is written then.
"""
import argparse
import csv
import hashlib
import json
import sqlite3
import sys
from collections import Counter
from contextlib import closing
from fractions import Fraction
from itertools import accumulate
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, "/opt/audit")
from source_audit import provenance  # noqa: E402  (the release's audit code, inside the image)

SCIENTIFIC = ("outcome", "correct_gene_rank", "candidate_count", "higher_score_count", "tied_score_count")
THRESHOLDS = (1, 3, 10)
CONDITIONS = ("untreated", "removed")


def require(condition, message):
    if not condition:
        raise ValueError(message)


def sha(path):
    with Path(path).open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def sha_json(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True).encode()).hexdigest()


def read_json(path):
    return json.loads(Path(path).read_text(encoding="utf-8"))


def credit(cell, threshold):
    """The stated rule, exactly: min(1, max(0, (k - higher) / tied)); an absent gene earns 0."""
    if cell["outcome"] == "not_ranked":
        return Fraction(0)
    require(cell["outcome"] == "ranked", "An execution error has no credit")
    return min(Fraction(1), max(Fraction(0), Fraction(threshold - cell["higher_score_count"], cell["tied_score_count"])))


def model_rebuilder(gene):
    """Phrank's normalized annotation file, rebuilt from the audit's table without the arm's normalizer.

    The file holds the distinct (term, gene) pairs, sorted, one line each; the
    audit rebuilds it the same way for the temporal run's final state
    (source_audit.provenance.verify_consumed_profiles). The returned function
    takes a set of row positions and describes the file that remains when those
    rows leave the table: its SHA-256, its number of pairs, its number of
    genes, and the number of pairs that left with the rows. A pair leaves only
    when every row that carries it is among the rows taken.
    """
    pair_of_row = list(zip(gene.hpo_id, gene.ncbi_gene_id))
    rows_of_pair, rows_of_gene = {}, {}
    for position, (term, identifier) in enumerate(pair_of_row):
        rows_of_pair.setdefault((term, identifier), set()).add(position)
        rows_of_gene.setdefault(identifier, set()).add(position)
    pairs = sorted(rows_of_pair)
    lines = [(term + "\t" + identifier + "\n").encode("utf-8") for term, identifier in pairs]
    number_of = {pair: number for number, pair in enumerate(pairs)}
    ends = list(accumulate(map(len, lines)))
    content = memoryview(b"".join(lines))

    def without(rows):
        rows = set(rows)
        lost = sorted(number_of[pair] for pair in {pair_of_row[position] for position in rows} if rows_of_pair[pair] <= rows)
        genes_lost = sum(rows_of_gene[identifier] <= rows for identifier in {pair_of_row[position][1] for position in rows})
        digest, start = hashlib.sha256(), 0
        for number in lost:
            digest.update(content[start:ends[number] - len(lines[number])])
            start = ends[number]
        digest.update(content[start:])
        return {"sha256": digest.hexdigest(), "pairs": len(pairs) - len(lost), "genes": len(rows_of_gene) - genes_lost,
                "pairs_lost": len(lost)}

    return without


def read_store(directory):
    directory = Path(directory)
    manifest = read_json(directory / "manifest.json")
    require(manifest["status"] == "complete" and manifest["failed_cells"] == 0 and manifest["pending_cells"] == 0,
            "Store is unfinished or holds execution errors: " + str(directory))
    require(sha(directory / "records.csv") == manifest["records"]["sha256"], "Exported records changed: " + str(directory))
    with closing(sqlite3.connect((directory / "results.sqlite").as_uri() + "?mode=ro", uri=True)) as connection:
        connection.row_factory = sqlite3.Row
        require(connection.execute("PRAGMA integrity_check").fetchone()[0] == "ok", "Corrupt store: " + str(directory))
        cells = {row["patient_id"]: dict(row) for row in connection.execute("SELECT * FROM results")}
    require(len(cells) == manifest["recorded_cells"], "Store row count differs from its manifest")
    metadata = {row["patient_id"]: row for row in read_json(directory / "patient_metadata.json")}
    require(set(metadata) == set(cells), "Patient metadata and cells differ")
    return manifest, cells, metadata


def read_temporal(directory, dataset_id):
    """Final-state and baseline cells of the temporal run's Phrank store, if the directory is given."""
    candidates = [path for path in Path(directory).iterdir() if (path / "results.sqlite").is_file()]
    require(len(candidates) == 1, "Expected one study directory in the temporal Phrank results")
    manifest = read_json(candidates[0] / "manifest.json")
    require(manifest["status"] == "complete" and manifest["failed_cells"] == 0 and manifest["pending_cells"] == 0,
            "The temporal Phrank store is unfinished")
    with closing(sqlite3.connect((candidates[0] / "results.sqlite").as_uri() + "?mode=ro", uri=True)) as connection:
        connection.row_factory = sqlite3.Row
        columns = "patient_id,dataset_id,dataset_index,outcome,correct_gene_rank,candidate_count,higher_score_count,tied_score_count"
        final = {row["patient_id"]: dict(row) for row in connection.execute(
            "SELECT " + columns + " FROM results WHERE dataset_id=?", (dataset_id,))}
        baseline = {row["patient_id"]: dict(row) for row in connection.execute(
            "SELECT " + columns + " FROM results WHERE dataset_index=0")}
    require(final and set(final) <= set(baseline), "The temporal store lacks final or baseline cells")
    return {"manifest_sha256": sha(candidates[0] / "manifest.json"), "final": final, "baseline": baseline}


def verify(arguments):
    execution_directory = Path(arguments.execution)
    checks = {}

    # records
    frozen = read_json(execution_directory / "removal-freeze.json")
    execution = read_json(execution_directory / "execution.json")
    identity = frozen["identity"]
    sealed = execution["status"] == "sealed_execution_complete"
    require(sealed or execution["status"] == "rehearsal_complete", "The execution did not complete")
    require(sealed == (identity["mode"] == "sealed") and execution["freeze_sha256"] == sha_json(identity),
            "Execution record and freeze do not belong together")
    require(all(gate["status"] == "passed" or (not sealed and gate["status"] == "differs_in_rehearsal") for gate in execution["gates"].values()),
            "The execution record holds a failed gate")
    for name, checksum in identity["code"].items():
        require(sha(HERE / name) == checksum, "The code beside this file is not the code of the freeze: " + name)
    plan = read_json(arguments.plan)
    require(sha(arguments.plan) == identity["plan_sha256"], "The plan is not the plan of the freeze")
    dataset_id = plan["release"]["dataset_id"]
    stores = {condition: read_store(execution_directory / condition) for condition in CONDITIONS}
    for condition, (manifest, cells, _) in stores.items():
        provenance_record = manifest["freeze"]["provenance"]
        require(provenance_record["condition"] == condition and provenance_record["freeze_sha256"] == execution["freeze_sha256"]
                and sha(execution_directory / condition / "records.csv") == execution["stores"][condition]["sha256"],
                "Store does not belong to this execution: " + condition)
        require(all(cell["dataset_id"] == dataset_id and cell["dataset_index"] == 0 for cell in cells.values()), "Unexpected cell: " + condition)
    untreated, removed = stores["untreated"][1], stores["removed"][1]
    metadata = stores["removed"][2]
    require(set(untreated) == set(removed), "The two conditions hold different patients")
    checks["records"] = {"patients": len(removed), "mode": identity["mode"], "scope": identity["scope"]}

    # inputs
    folder = Path(arguments.proof_inputs) / "hpo"
    for name in ("phenotype.hpoa", "genes_to_phenotype.txt"):
        require(sha(folder / name) == identity["inputs"][name]["sha256"] == plan["release"]["files"][name],
                "Annotation file is not the one of the freeze: " + name)
    checks["inputs"] = {name: identity["inputs"][name]["sha256"] for name in ("phenotype.hpoa", "genes_to_phenotype.txt")}

    # rows: the filter's removed rows against the audit's attribution
    gene = provenance.annotation_index(folder)
    by_owner = {owner: set(map(int, positions)) for owner, positions in gene.groupby("owner").indices.items()}
    by_key = {key: set(map(int, positions)) for key, positions in gene.groupby(["disease_id", "hpo_id"]).indices.items()}
    by_gene = Counter(gene.ncbi_gene_id)
    owned_by_gene = Counter(zip(gene.ncbi_gene_id, gene.owner))
    interventions = {}
    for path in sorted((execution_directory / "interventions").glob("*.json")):
        record = read_json(path)
        interventions[record["publication"]] = record
    publications = {"PMID:" + str(item["publication"]["pmid"]) for item in metadata.values()}
    require(set(interventions) == publications, "Intervention records and evaluated publications differ")
    rebuild = model_rebuilder(gene)
    published = rebuild(())
    recorded = execution["gates"]["untreated_normalization"]["detail"]["normalized"]
    require(published["sha256"] == recorded["annotations"], "The published model is not the audit's table as distinct (term, gene) pairs")
    rows_removed, changed = 0, {}
    for label, record in interventions.items():
        assertions = {tuple(item) for item in record["filter"]["positive_assertions_removed"]}
        require(len(assertions) == len(record["filter"]["positive_assertions_removed"])
                == record["filter"]["hpoa"]["counts"]["positive_assertions_all_support_removed"], "Inconsistent filter report: " + label)
        by_filter = set().union(*(by_key.get(key, set()) for key in assertions)) if assertions else set()
        by_audit = by_owner.get(label, set())
        require(by_filter == by_audit, "Removed rows differ from the audit's attribution: %s (filter %d, audit %d, common %d)" % (
            label, len(by_filter), len(by_audit), len(by_filter & by_audit)))
        require(len(by_filter) == record["filter"]["genes"]["counts"].get("source_exclusive_rows_removed", 0),
                "Removed row count differs from the filter's own count: " + label)
        require(record["annotations"]["omitted_unresolved_rows"] == 0 and record["annotations"]["resolved_alias_rows"] == 0,
                "The direct comparison of rows and candidates does not apply to this release: " + label)
        # models: the file Phrank was given for this publication, rebuilt from the audit's table alone.
        model = rebuild(by_audit)
        require(record["normalized"] == {"dag": recorded["dag"], "annotations": model["sha256"]},
                "The model after removal is not the published release without the audit's rows: " + label)
        require((record["annotations"]["source_rows"], record["annotations"]["unique_pairs"], record["annotations"]["candidate_genes"])
                == (len(gene) - len(by_audit), model["pairs"], model["genes"]), "Model counts differ from the audit's table: " + label)
        changed[label] = model["pairs_lost"] > 0
        require(changed[label] == (model["sha256"] != published["sha256"]) == record["model_changed"],
                "The record's statement about a changed model disagrees with the audit: " + label)
        rows_removed += len(by_filter)
    checks["rows"] = {"publications": len(interventions), "publications_with_rows": sum(bool(by_owner.get(label)) for label in interventions),
                      "gene_phenotype_rows": int(len(gene)), "rows_removed_in_all": rows_removed}
    checks["models"] = {"published_annotations_sha256": published["sha256"], "published_pairs": published["pairs"],
                        "published_genes": published["genes"], "rebuilt": len(interventions), "changed": sum(changed.values()),
                        "rows_removed_but_model_unchanged": sum(bool(by_owner.get(label)) and not changed[label] for label in interventions)}

    # classes, unchanged, credits
    temporal = read_temporal(arguments.temporal, dataset_id) if arguments.temporal else None
    require(temporal is not None or not sealed, "The sealed execution is verified against the temporal run's store")
    cases, classes, unchanged = [], Counter(), 0
    for patient in sorted(removed):
        before, after = untreated[patient], removed[patient]
        diagnostics = json.loads(after["diagnostics"])
        label = "PMID:" + str(metadata[patient]["publication"]["pmid"])
        entrez = diagnostics["expected_gene"]["entrez_id"]
        require(json.loads(before["diagnostics"])["expected_gene"]["entrez_id"] == entrez, "Causal gene differs between conditions: " + patient)
        total, own = by_gene.get(entrez, 0), owned_by_gene.get((entrez, label), 0)
        category = provenance.category(total, own)
        require((before["outcome"] == "not_ranked") == (category == "gene_absent"),
                "Untreated candidate status disagrees with the audit: " + patient)
        require((after["outcome"] == "not_ranked") == (category in ("gene_absent", "all_exclusive")),
                "Candidate status after removal disagrees with the audit: " + patient)
        if not changed[label]:
            require(all(before[name] == after[name] for name in SCIENTIFIC), "Cells differ although the audit finds the model unchanged: " + patient)
            unchanged += 1
        row = {"patient_id": patient, "publication": label, "entrez_id": entrez, "audit_class": category,
               "gene_rows": total, "gene_rows_own_publication_only": own, "publication_rows_removed": len(by_owner.get(label, ())),
               "publication_model_changed": changed[label],
               "in_temporal_cohort": bool(temporal and patient in temporal["final"])}
        for condition, cell in (("untreated", before), ("removed", after)):
            require(cell["outcome"] in ("ranked", "not_ranked"), "Execution error present: " + patient)
            if cell["outcome"] == "ranked":
                require(0 <= cell["higher_score_count"] and 1 <= cell["tied_score_count"] <= cell["candidate_count"] - cell["higher_score_count"]
                        and cell["correct_gene_rank"] == cell["higher_score_count"] + 1
                        and json.loads(cell["diagnostics"])["score_validation"]["status"] == "passed", "Invalid ranked cell: " + patient)
            row[condition + "_outcome"] = cell["outcome"]
            row[condition + "_higher"], row[condition + "_tied"], row[condition + "_candidates"] = (
                cell["higher_score_count"], cell["tied_score_count"], cell["candidate_count"])
            for threshold in THRESHOLDS:
                exact = credit(cell, threshold)
                require(abs(float(exact) - cell["top%d_credit" % threshold]) <= 1e-12, "Stored credit differs from the rule: " + patient)
                row["%s_top%d" % (condition, threshold)] = "%d/%d" % (exact.numerator, exact.denominator)
        if temporal and patient in temporal["final"]:
            final, start = temporal["final"][patient], temporal["baseline"][patient]
            require(all(final[name] == before[name] for name in SCIENTIFIC), "Untreated cell differs from the temporal run: " + patient)
            require(start["outcome"] in ("ranked", "not_ranked"), "The temporal baseline is an execution error: " + patient)
            row["historical_dataset_id"], row["historical_outcome"] = start["dataset_id"], start["outcome"]
            for threshold in THRESHOLDS:
                exact = credit(start, threshold)
                row["historical_top%d" % threshold] = "%d/%d" % (exact.numerator, exact.denominator)
        classes[category] += 1
        cases.append(row)
    cohort = [row for row in cases if row["in_temporal_cohort"]]
    if temporal:
        missing = sorted(set(temporal["final"]) - set(removed))
        require(not (sealed and missing), "Temporal cohort patients absent from the execution: " + str(missing[:10]))
        checks["temporal"] = {"temporal_final_cells": len(temporal["final"]), "compared": len(cohort), "absent_from_execution": len(missing),
                              "temporal_manifest_sha256": temporal["manifest_sha256"]}
    checks["classes"] = {"all_patients": dict(classes), "temporal_cohort": dict(Counter(row["audit_class"] for row in cohort))}
    checks["unchanged"] = {"patients_of_publications_with_the_published_model": unchanged}
    checks["credits"] = {"cells": 2 * len(cases), "execution_errors": 0}

    output = Path(arguments.output)
    output.mkdir(parents=True, exist_ok=True)
    fields = sorted({name for row in cases for name in row}, key=lambda name: (name not in ("patient_id", "publication", "entrez_id"), name))
    with (output / "cases.csv").open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=fields, lineterminator="\n", restval="")
        writer.writeheader()
        writer.writerows(cases)
    report = {"status": "verified", "mode": identity["mode"], "sealed": sealed, "freeze_sha256": execution["freeze_sha256"],
              "execution_sha256": sha(execution_directory / "execution.json"), "checks": checks,
              "cases": {"sha256": sha(output / "cases.csv"), "rows": len(cases)},
              "verifier_sha256": sha(Path(__file__)), "audit_sha256": sha(Path(provenance.__file__)),
              "reference": "source_audit.provenance of the temporal run's source-proof image; no ranking was repeated",
              "interpretation": "Verification of records only. Accuracy and paired tables are produced separately from cases.csv."}
    (output / "removal-verification.json").write_text(json.dumps(report, indent=2, allow_nan=False) + "\n", encoding="utf-8", newline="\n")
    print(json.dumps(report, indent=2))
    return 0


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--execution", type=Path, default=Path("/execution"), help="Output directory of phrank_removal.py run, read-only.")
    parser.add_argument("--proof-inputs", type=Path, default=Path("/proof-inputs"))
    parser.add_argument("--temporal", type=Path, default=Path("/runs/phrank"),
                        help="The temporal run's Phrank result directory, read-only. Required for a sealed execution.")
    parser.add_argument("--plan", type=Path, default=HERE / "removal-plan.json", help="The plan the execution was frozen for.")
    parser.add_argument("--output", type=Path, default=Path("/output"))
    return verify(parser.parse_args(argv))


if __name__ == "__main__":
    sys.exit(main())
