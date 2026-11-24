"""Layer 2, Analysis D: our Exomiser arm against an independent group's public Exomiser outputs.

A public deposit (Zenodo record 22967674, version 2) holds native Exomiser
14.1.0 outputs on data release 2508 for cases that are also in our catalogue.
Our Exomiser arm (engine 15.1.0) scored the same patients at the data state
built from release 2508, used as shipped. This program compares the two for
the patients present in both, at the level our stores keep: the causal gene.

  1. Phenotype scores of the causal gene (the gene's phenotype score and its
     human, mouse, fish and interaction-network parts). They do not depend on
     the background genome, so agreement to the deposit's printed precision
     is the expectation and a disagreement is informative.
  2. The rank of the causal gene, described only: variant scoring, engine
     version, preset and background genome differ, so ranks are expected to
     agree loosely.
  3. What was the same and what was not in the inputs: phenotype terms,
     causal alleles, background genome.

No execution is repeated on either side. The data state involves no
conversion of an old release, so this comparison says nothing about
conversions; it checks our native execution at one recent release.

Reads the temporal run's Exomiser result store and supplement (--root) and
the two deposit files, fetched by deposit_files.py and equal to the pins in
the temporal run's source (--materials). Writes cases.csv (one row per shared
patient), summary.csv and verification.json below --output.
"""
import argparse
import csv
import io
import json
import sqlite3
import statistics
import sys
import tarfile
import tempfile
import zipfile
from collections import Counter
from contextlib import closing
from pathlib import Path

sys.path.insert(0, "/opt/analysis")

import fresh_analysis as main

COMPONENT = "2508_phenotype"
CHANNELS = (("phenotype", "EXOMISER_GENE_PHENO_SCORE"), ("human", "HUMAN_PHENO_SCORE"), ("mouse", "MOUSE_PHENO_SCORE"),
            ("fish", "FISH_PHENO_SCORE"), ("network", "WALKER_SCORE"))
PRINTED = 0.00005 + 1e-9       # the deposit's gene table prints four decimals
MODES = {"AUTOSOMAL_DOMINANT": "AD", "AUTOSOMAL_RECESSIVE": "AR", "X_DOMINANT": "XD", "X_RECESSIVE": "XR", "MITOCHONDRIAL": "MT"}


def printed_equal(ours, theirs):
    """Equal to the precision the deposit prints (four decimals)."""
    return abs(ours - theirs) <= PRINTED


def contig(name):
    """One spelling for a chromosome: our variant audit numbers X, Y and the mitochondrial genome 23, 24 and 25."""
    name = str(name).removeprefix("chr")
    return {"X": "23", "Y": "24", "M": "25", "MT": "25"}.get(name.upper(), name)


def alleles(text):
    """chromosome-position-reference-alternative keys of the deposit's variants field."""
    found = set()
    for item in text.replace("|", ";").split(";"):
        item = item.strip()
        if not item:
            continue
        parts = item.split(":")[0].split("-")
        main.require(len(parts) == 4 and parts[1].isdigit(), "Unexpected variant in the deposit's answer key: " + item)
        found.add((contig(parts[0]), int(parts[1]), parts[2], parts[3]))
    return found


def within(row, k, side):
    """Is the causal gene among the first k: in our cell ("our") or in the deposit's output ("deposit")?"""
    if side == "our":
        return row["our_outcome"] == "ranked" and row["our_rank"] is not None and row["our_rank"] <= k
    return bool(row["deposit_returned"]) and row["deposit_rank"] is not None and row["deposit_rank"] <= k


def gene_places(table):
    """Each gene's place among distinct genes, in the order of the deposit's gene table.

    The table has one row per gene and mode of inheritance, so its row number is not a gene's rank: a gene with two
    rows above pushes every later gene down by one. The place among distinct genes is the gene-level rank.
    """
    main.require(all(int(first["#RANK"]) <= int(second["#RANK"]) for first, second in zip(table, table[1:])), "The deposit's gene table is not in rank order")
    places = {}
    for item in table:
        places.setdefault((item["ENTREZ_GENE_ID"], item["GENE_SYMBOL"]), len(places) + 1)
    return places


def our_scores(records):
    """Phenotype scores of the causal gene in our retained native record(s)."""
    main.require(records, "No native record to read scores from")
    scores = []
    for record in records:
        # The engine's JSON leaves out a field whose value is zero or empty (a gene without phenotype evidence has
        # no priorityScore, one without a scored variant no variantScore). An absent score is read as zero and the
        # absence is kept, so that a zero of ours against a non-zero score of the deposit shows as a difference.
        evidence = record.get("priorityResults", {}).get("HIPHIVE_PRIORITY", {})
        by_organism = {}
        for item in evidence.get("phenotypeEvidence", []):
            organism = item["model"]["organism"]
            by_organism[organism] = max(by_organism.get(organism, 0.0), float(item["score"]))
        scores.append({"phenotype": float(record.get("priorityScore", 0.0)), "human": by_organism.get("HUMAN", 0.0), "mouse": by_organism.get("MOUSE", 0.0),
                       "fish": by_organism.get("FISH", 0.0), "network": float(evidence.get("ppiScore", 0.0)),
                       "variant": float(record.get("variantScore", 0.0)), "combined": float(record.get("combinedScore", 0.0)),
                       "phenotype_field_absent": "priorityScore" not in record,
                       # The gene's phenotype score under each mode of inheritance, as the engine reports it.
                       "by_mode": {MODES[item["modeOfInheritance"]]: float(item.get("phenotypeScore", 0.0))
                                   for item in record.get("geneScores", []) if item.get("modeOfInheritance") in MODES},
                       # The modes the gene is compatible with in this genome: those with a contributing variant.
                       "compatible": {MODES[item["modeOfInheritance"]] for item in record.get("geneScores", [])
                                      if item.get("modeOfInheritance") in MODES and item.get("contributingVariants")}})
    # Several records of one gene (modes of inheritance) share the gene's phenotype scores.
    for name in ("phenotype", "human", "mouse", "fish", "network"):
        main.require(max(item[name] for item in scores) - min(item[name] for item in scores) <= 1e-12, "Records of one gene differ in a phenotype score: " + name)
    best = max(scores, key=lambda item: item["combined"])
    return best, len(scores)


def deposit(materials):
    receipt = main.read_json(Path(materials) / "deposit.json")
    main.require(receipt["status"] == "passed", "The deposit files were not acquired")
    folder = Path(materials) / "deposit"
    for name, entry in receipt["files"].items():
        main.require(entry["equals_the_pin"] and main.sha(folder / name) == entry["sha256"], "A deposit file is not the pinned one: " + name)
    answers, backgrounds, packets = {}, {}, {}
    with tarfile.open(folder / "repository_snapshot.tar.gz") as archive:
        for member in archive:
            if not member.isfile():
                continue
            if member.name.endswith("/cohort/answers.csv"):
                answers = {row["packet_id"]: row for row in csv.DictReader(io.TextIOWrapper(archive.extractfile(member), encoding="utf-8"))}
            elif member.name.endswith("/cohort/background_assignment.csv"):
                backgrounds = {row["case_id"]: row["sample"] for row in csv.DictReader(io.TextIOWrapper(archive.extractfile(member), encoding="utf-8"))}
            elif "/cohort/sanitized/" in member.name and member.name.endswith(".json"):
                packet = json.load(archive.extractfile(member))
                features = packet.get("phenotypicFeatures", [])
                packets[packet["id"]] = (frozenset(item["type"]["id"] for item in features if not item.get("excluded")),
                                         frozenset(item["type"]["id"] for item in features if item.get("excluded")))
    main.require(answers and backgrounds and packets, "The repository snapshot lacks the answer key, the background assignment or the phenopackets")
    return receipt, answers, backgrounds, packets


def deposit_outputs(materials, wanted):
    """Per case: the causal gene's rows of the deposit's gene table, its gene-level rank, the status of the run."""
    index, tables, rankings = {}, {}, {}
    with tarfile.open(Path(materials) / "deposit" / "exomiser_outputs.tar.gz") as archive:
        for member in archive:
            if not member.isfile():
                continue
            parts = member.name.split("/")
            if member.name == "exomiser/index.csv":
                index = {row["case_id"]: row for row in csv.DictReader(io.TextIOWrapper(archive.extractfile(member), encoding="utf-8"))}
            elif len(parts) == 3 and parts[1] in wanted and parts[2] == "exomiser.genes.tsv":
                rows = list(csv.DictReader(io.TextIOWrapper(archive.extractfile(member), encoding="utf-8"), delimiter="\t"))
                tables[parts[1]] = rows
            elif len(parts) == 3 and parts[1] in wanted and parts[2] == "exomiser_ranking.json":
                rankings[parts[1]] = json.load(archive.extractfile(member))
    main.require(index, "The deposit's outputs have no index")
    return index, tables, rankings


def run(root, materials, output):
    root, output = Path(root), Path(output)
    output.mkdir(parents=True, exist_ok=True)
    receipt, answers, backgrounds, packets = deposit(materials)
    stores = list((root / "results/native/main/exomiser").glob("*/results.sqlite"))
    main.require(len(stores) == 1, "Ambiguous Exomiser result directory")
    directory = stores[0].parent
    manifest = main.read_json(directory / "manifest.json")
    main.require(manifest["status"] == "complete" and manifest["failed_cells"] == 0, "The Exomiser arm is not complete")
    with zipfile.ZipFile(directory / "evidence" / "engine.zip") as archive:
        engine = json.loads(archive.read("engine.json"))["version"]
    cells = {}
    with closing(sqlite3.connect("file:" + stores[0].as_posix() + "?mode=ro", uri=True)) as connection:
        states = [dataset for dataset, status in connection.execute("SELECT dataset_id, status FROM datasets")
                  if any(item["component"] == COMPONENT for item in json.loads(status)["acquisition"]["archives"])]
        main.require(len(states) == 1, "Not exactly one data state uses phenotype release 2508")
        for row in connection.execute("SELECT patient_id, dataset_index, outcome, correct_gene_rank, higher_score_count, tied_score_count, candidate_count, "
                                      "top1_credit, top10_credit, diagnostics FROM results WHERE dataset_id=?", (states[0],)):
            cells[row[0]] = row[1:]
    donors = {}
    with (root / "results/release-checks/supplement/exomiser/background-assignments.csv").open(encoding="utf-8", newline="") as stream:
        for row in csv.DictReader(stream):
            donors[row["patient_id"]] = row["background_sample"]
    shared = sorted(patient for patient in answers if patient in cells)
    main.require(shared, "No deposit case has a cell of ours at that state")
    wanted = {answers[patient]["case_id"] for patient in shared}
    index, tables, rankings = deposit_outputs(materials, wanted)
    versions = Counter()
    rows = []
    for patient in shared:
        answer = answers[patient]
        case = answer["case_id"]
        position, outcome, rank, higher, tied, candidates, top1, top10, diagnostics = cells[patient]
        diagnostics = json.loads(diagnostics)
        gene = str(diagnostics["expected_gene"]["entrez_id"])
        main.require(index[case]["status"] == "ok" and case in tables and case in rankings, "The deposit has no completed output for " + case)
        versions[rankings[case]["runMetadata"]["exomiserVersion"]] += 1
        theirs = [item for item in tables[case] if item["ENTREZ_GENE_ID"] == gene]
        listed = [item for item in rankings[case]["geneRanking"] if str(item.get("entrezId")) == gene]
        places = gene_places(tables[case])
        row = dict(patient_id=patient, case_id=case, tier=answer["tier"], publication="PMID:" + answer["source_pmid"], gene_id=gene,
                   our_cell="baseline" if position == 0 else "later", our_outcome=outcome, our_rank=None if rank is None else int(rank),
                   our_higher=higher, our_tied=tied, our_candidates=candidates, our_top1_credit=top1, our_top10_credit=top10,
                   deposit_returned=bool(theirs),
                   # The gene-level rank: the gene's place among distinct genes in the deposit's gene table. The deposit's
                   # own gene ranking lists only its first genes; where it lists the gene, the two are compared.
                   deposit_rank=min((place for (identifier, _), place in places.items() if identifier == gene), default=None),
                   deposit_own_ranking=min((int(item["rank"]) for item in listed), default=None),
                   deposit_table_row=min((int(item["#RANK"]) for item in theirs), default=None),
                   deposit_genes=rankings[case]["totalGenes"], deposit_distinct_genes_in_table=len(places))
        observed, excluded = packets[case]
        signed = diagnostics["phenotype_input"]
        row["observed_terms_identical"] = frozenset(signed["source_observed_hpo_ids"]) == observed
        row["excluded_terms_identical"] = frozenset(signed["source_excluded_hpo_ids"]) == excluded
        row["background_identical"] = donors.get(patient) == backgrounds[case]
        ours_alleles = {(contig(item["chrom"]), int(item["pos"]), item["ref"], item["alt"])
                        for item in diagnostics["variant_resource_audit"]["normalized_causal_variants"]}
        row["causal_alleles_identical"] = ours_alleles == alleles(answer["variants"])
        if outcome == "ranked" and theirs:
            ours, records = our_scores(diagnostics["native_causal_gene_records"])
            for name, column in CHANNELS:
                values = {float(item[column]) for item in theirs}
                # The gene table has one row per mode of inheritance. The four parts are the gene's own and equal in
                # every row; the gene's phenotype score is reported per mode, and its largest value is the gene's.
                main.require(name == "phenotype" or len(values) == 1, "Rows of one gene differ in a part of the phenotype score in the deposit: " + case)
                row["our_" + name] = ours[name]
                row["deposit_" + name] = max(values)
                row[name + "_equal_as_printed"] = printed_equal(row["our_" + name], row["deposit_" + name])
            # Per mode of inheritance the engine multiplies the phenotype score by a factor that is smaller for a mode
            # the gene is not compatible with in the genome at hand. A row of the deposit's table exists for a mode
            # compatible in its genome; the comparison is like for like only where the mode is compatible in ours too.
            modes = [(item["MOI"], float(item["EXOMISER_GENE_PHENO_SCORE"])) for item in theirs]
            main.require(all(mode in ours["by_mode"] for mode, _ in modes), "A mode of the deposit's gene table is absent from our record: " + case)
            row["modes_compared"] = len(modes)
            row["modes_equal_as_printed"] = sum(printed_equal(ours["by_mode"][mode], value) for mode, value in modes)
            compatible = [(mode, value) for mode, value in modes if mode in ours["compatible"]]
            row["modes_compatible_in_both"] = len(compatible)
            row["modes_equal_compatible_in_both"] = sum(printed_equal(ours["by_mode"][mode], value) for mode, value in compatible)
            row["our_phenotype_field_absent"] = ours["phenotype_field_absent"]
            row["our_variant"], row["our_combined"] = ours["variant"], ours["combined"]
            row["deposit_variant"] = max(float(item["EXOMISER_GENE_VARIANT_SCORE"]) for item in theirs)
            row["deposit_combined"] = max(float(item["EXOMISER_GENE_COMBINED_SCORE"]) for item in theirs)
        rows.append(row)
    main.save_csv(output / "cases.csv", rows)

    both = [row for row in rows if row["our_outcome"] == "ranked" and row["deposit_returned"]]
    count = lambda name, condition, scope, among: dict(measure=name, value=sum(1 for row in among if condition(row)), of=len(among), scope=scope)
    summary = [dict(measure="patients in both", value=len(rows), of=len(answers), scope="deposit cases with a cell of ours at the state of release 2508"),
               dict(measure="publications", value=len({row["publication"] for row in rows}), of=len(rows), scope="shared patients"),
               count("primary tier", lambda row: row["tier"] == "primary", "shared patients", rows),
               count("our baseline cell", lambda row: row["our_cell"] == "baseline", "shared patients", rows),
               count("causal gene returned by both", lambda row: row["our_outcome"] == "ranked" and row["deposit_returned"], "shared patients", rows),
               count("returned only by ours", lambda row: row["our_outcome"] == "ranked" and not row["deposit_returned"], "shared patients", rows),
               count("returned only by the deposit", lambda row: row["our_outcome"] != "ranked" and row["deposit_returned"], "shared patients", rows),
               count("returned by neither", lambda row: row["our_outcome"] != "ranked" and not row["deposit_returned"], "shared patients", rows)]
    for name, _ in CHANNELS:
        summary.append(count(name + " score equal as printed", lambda row, name=name: row[name + "_equal_as_printed"], "causal gene returned by both", both))
    summary.append(count("all five scores equal as printed", lambda row: all(row[name + "_equal_as_printed"] for name, _ in CHANNELS), "causal gene returned by both", both))
    summary += [count("gene phenotype score above zero in both", lambda row: row["our_phenotype"] > 0 and row["deposit_phenotype"] > 0, "causal gene returned by both", both),
                count("gene phenotype score zero in both", lambda row: row["our_phenotype"] == 0 and row["deposit_phenotype"] == 0, "causal gene returned by both", both),
                dict(measure="per-mode phenotype scores equal as printed", value=sum(row["modes_equal_as_printed"] for row in both),
                     of=sum(row["modes_compared"] for row in both), scope="rows of the deposit's gene table for the causal gene (one per mode of inheritance compatible in its genome)"),
                dict(measure="per-mode phenotype scores equal as printed where the mode is compatible in both genomes", value=sum(row["modes_equal_compatible_in_both"] for row in both),
                     of=sum(row["modes_compatible_in_both"] for row in both), scope="those rows whose mode has a contributing variant in our record too")]
    returned = [row for row in rows if row["deposit_returned"]]
    listed = [row for row in returned if row["deposit_own_ranking"] is not None]
    summary += [count("causal gene listed in the deposit's own gene ranking", lambda row: row["deposit_own_ranking"] is not None, "causal gene returned by the deposit", returned),
                count("gene-level rank from the gene table equals the deposit's own ranking", lambda row: row["deposit_rank"] == row["deposit_own_ranking"],
                      "causal gene listed in the deposit's own gene ranking", listed),
                count("distinct genes of the gene table equal the deposit's gene count", lambda row: row["deposit_distinct_genes_in_table"] == row["deposit_genes"], "shared patients", rows)]
    gaps = [abs(row["our_rank"] - row["deposit_rank"]) for row in both]
    summary += [count("same rank", lambda row: row["our_rank"] == row["deposit_rank"], "causal gene returned by both", both),
                count("ranks within 1", lambda row: abs(row["our_rank"] - row["deposit_rank"]) <= 1, "causal gene returned by both", both),
                count("ranks within 5", lambda row: abs(row["our_rank"] - row["deposit_rank"]) <= 5, "causal gene returned by both", both),
                dict(measure="median absolute rank difference", value=statistics.median(gaps) if gaps else None, of=len(both), scope="causal gene returned by both"),
                dict(measure="largest absolute rank difference", value=max(gaps) if gaps else None, of=len(both), scope="causal gene returned by both")]
    top = within
    for k in (1, 10):
        summary += [count("rank within top %d in both" % k, lambda row, k=k: top(row, k, "our") and top(row, k, "deposit"), "shared patients", rows),
                    count("rank within top %d only in ours" % k, lambda row, k=k: top(row, k, "our") and not top(row, k, "deposit"), "shared patients", rows),
                    count("rank within top %d only in the deposit" % k, lambda row, k=k: not top(row, k, "our") and top(row, k, "deposit"), "shared patients", rows),
                    count("rank within top %d in neither" % k, lambda row, k=k: not top(row, k, "our") and not top(row, k, "deposit"), "shared patients", rows)]
    for name in ("observed_terms_identical", "excluded_terms_identical", "causal_alleles_identical", "background_identical"):
        summary.append(count(name.replace("_", " "), lambda row, name=name: row[name], "shared patients", rows))
    for item in summary:      # counts are written as whole numbers; a missing value stays empty
        for name in ("value", "of"):
            item[name] = "" if item[name] is None else str(int(item[name])) if float(item[name]).is_integer() else str(item[name])
    main.save_csv(output / "summary.csv", summary)
    report = dict(status="passed", code_sha256=main.sha(Path(__file__)), executions_performed=0, data_state=states[0], phenotype_component=COMPONENT,
        our_engine=engine, deposit_engine=dict(versions), shared_patients=len(rows),
        inputs=dict(deposit_record=main.sha(Path(materials) / "deposit.json"), exomiser_manifest=main.sha(directory / "manifest.json"),
                    deposit_files={name: entry["sha256"] for name, entry in receipt["files"].items()}),
        outputs={path.name: main.sha(path) for path in sorted(output.glob("*.csv"))},
        not_controlled=["engine version (ours %s, the deposit's as listed)" % engine, "analysis preset", "background genome",
                        "our rank is the number of genes scoring higher plus one; the deposit's is the gene's place among distinct genes in the order of its gene table"],
        interpretation="A causal-gene-level comparison on clustered patients at one recent release used as shipped. Agreement of the phenotype scores "
                       "checks our native execution; it does not test the conversion of older releases. Ranks are described, not tested.")
    main.save_json(output / "verification.json", report)
    return report


def verify(root, materials, output):
    expected = main.read_json(Path(output) / "verification.json")
    main.require({path.name: main.sha(path) for path in Path(output).glob("*.csv")} == expected["outputs"], "Analysis D outputs changed")
    with tempfile.TemporaryDirectory() as scratch:
        actual = run(root, materials, Path(scratch) / "output")
    main.require(actual == expected, "Analysis D differs on regeneration")
    return dict(status="passed", recalculated_files=len(expected["outputs"]))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--root", type=Path, default=Path("/repository"))
    parser.add_argument("--materials", type=Path, default=Path("/materials"))
    parser.add_argument("--output", type=Path, default=Path("/output/analysis-d"))
    parser.add_argument("--verify", action="store_true")
    arguments = parser.parse_args()
    result = (verify if arguments.verify else run)(arguments.root, arguments.materials, arguments.output)
    print(json.dumps({key: result[key] for key in result if key in ("status", "recalculated_files", "shared_patients", "data_state")}))
