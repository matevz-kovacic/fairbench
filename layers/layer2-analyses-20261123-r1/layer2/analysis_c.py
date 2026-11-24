"""Layer 2, Analysis C: baseline annotation status against the provenance class at the final release.

Two groups are kept apart and are never merged into one another.

  The PROVENANCE class is defined at each system's FINAL resource state by the
  temporal run's own source audit: every association of the causal gene cites
  only the patient's own publication (all exclusive), some do, none does (no
  exclusive support), or the gene has no association at the final release.
  It carries the attribution statement.

  The BASELINE STATUS is defined on each patient's own BASELINE state: is a
  phenotype association linked to the causal gene in that snapshot? It is
  given twice. "snapshot": read from the ORIGINAL files of the baseline
  release, each source in its own file and with that release's own gene-disease
  links. "tool_visible": what the system's configuration read at that state,
  from the temporal run's own records. Where the two differ the patient is
  listed; such a difference is neither a conversion loss nor curation lag.

Nothing is ranked or scored here. The program reads the temporal run's saved
outputs (--root), the original annotation files re-acquired and checked
against the hashes that run recorded, and the tables copied out of the
original Exomiser databases (--materials). Credits are the run's own.

Definitions fixed before this program was written (experiment report 1,
section 4.4, approved by the author on 2026-11-23):
  a. baseline status is defined on the snapshot; the tool-visible status is
     reported beside it;
  b. Exomiser's provenance class uses the phenotype-aspect pairs of the
     causal gene's native human profile as its denominator;
  c. a causal gene without an association at the final release has one label,
     "no_association_final", with LIRICAL's two kinds kept as a detail;
  d. everything is at gene level, not disease level;
  e. Exomiser states are joined to databases by the phenotype component the
     run recorded for the state, not by a state identifier.
"""
import argparse
import csv
import json
import math
import sys
import tempfile
from collections import Counter, defaultdict
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, "/opt/analysis")
sys.path.insert(0, "/opt/audit")
sys.path.insert(0, "/app")

import fresh_analysis as main
import hpo_source_reader
from proof_stats import accounting

CLASSES = ("all_exclusive", "some_exclusive", "no_exclusive_support", "no_association_final")
STATUSES = ("unannotated_at_baseline", "annotated_at_baseline")
DEFINITIONS = ("snapshot", "tool_visible")
FINAL_LABEL = {"all_exclusive": "all_exclusive", "some_exclusive": "some_exclusive", "none_exclusive": "no_exclusive_support",
               "none_exclusive_recorded": "no_exclusive_support", "gene_absent": "no_association_final",
               "no_mapped_disease": "no_association_final", "no_phenotype_assertions": "no_association_final"}
NULL = "\\N"


def gene_id(value):
    text = str(value).strip()
    main.require(text.replace(".0", "").isdigit(), "Causal gene without an NCBI Gene identifier: " + text)
    return str(int(float(text)))


# ---------------------------------------------------------------- original files

def gene_file(path):
    """NCBI Gene identifiers, and symbols by identifier, of an original genes_to_phenotype.txt (three published layouts)."""
    identifiers, by_symbol = set(), defaultdict(set)
    with Path(path).open(encoding="utf-8-sig", newline="") as stream:
        header = stream.readline().rstrip("\r\n")
        if header.startswith("#Format: "):
            columns = header.removeprefix("#Format: ").split("<tab>")
            gene, symbol, layout = "entrez-gene-id", "entrez-gene-symbol", "format_line_nine_columns"
        else:
            columns = header.split("\t")
            gene, symbol = "ncbi_gene_id", "gene_symbol"
            layout = "named_%d_columns" % len(columns)
        main.require(gene in columns and symbol in columns, "Unrecognized gene annotation header: " + header[:160])
        at, name = columns.index(gene), columns.index(symbol)
        for line in stream:
            line = line.rstrip("\r\n")
            if not line or line.startswith("#"):
                continue
            values = line.split("\t")
            main.require(len(values) == len(columns), "A row of %s has another column count than its header" % path)
            main.require(values[at].isdigit(), "Unexpected gene identifier in %s: %s" % (path, values[at][:40]))
            identifiers.add(values[at])
            by_symbol[values[name]].add(values[at])
    main.require(identifiers, "No gene row in " + str(path))
    return identifiers, by_symbol, layout


def lirical_snapshot(folder):
    """Per gene: diseases linked in genes_to_disease.txt, and those with at least one positive row in phenotype.hpoa."""
    with (Path(folder) / "phenotype.hpoa").open(encoding="utf-8-sig", newline="") as stream:
        positive = {row["database_id"] for row in hpo_source_reader.rows(stream) if not row["qualifier"]}
    linked = defaultdict(set)
    with (Path(folder) / "genes_to_disease.txt").open(encoding="utf-8-sig", newline="") as stream:
        reader = csv.DictReader(stream, delimiter="\t")
        main.require({"ncbi_gene_id", "disease_id"} <= set(reader.fieldnames or ()), "Unrecognized genes_to_disease.txt header")
        for row in reader:
            identifier = row["ncbi_gene_id"].removeprefix("NCBIGene:")
            main.require(identifier.isdigit(), "Unexpected gene identifier in genes_to_disease.txt: " + row["ncbi_gene_id"][:40])
            linked[identifier].add(row["disease_id"])
    main.require(positive and linked, "Empty LIRICAL original files in " + str(folder))
    return linked, positive


def table(path):
    with Path(path).open(encoding="utf-8", newline="") as stream:
        reader = csv.reader(stream, delimiter="\t", quoting=csv.QUOTE_NONE)
        header = next(reader)
        for values in reader:
            main.require(len(values) == len(header), "A row of %s has another column count than its header" % path)
            yield dict(zip(header, values))


def exomiser_snapshot(folder):
    """Per gene: diseases linked in the original database's DISEASE table, and those with terms in DISEASE_HP."""
    receipt = main.read_json(Path(folder) / "export.json")
    main.require(receipt["status"] == "passed", "The table export did not pass: " + str(folder))
    for name, entry in receipt["outputs"].items():
        main.require(main.sha(Path(folder) / name) == entry["sha256"], "An exported table changed: %s/%s" % (folder, name))
    with_terms = set()
    for row in table(Path(folder) / "DISEASE_HP.tsv"):
        if row["HP_ID"] not in ("", NULL) and any(term.strip() for term in row["HP_ID"].split(",")):
            with_terms.add(row["DISEASE_ID"])
    linked = defaultdict(set)
    for row in table(Path(folder) / "DISEASE.tsv"):
        if row["GENE_ID"] not in ("", NULL):
            linked[str(int(row["GENE_ID"]))].add(row["DISEASE_ID"])
    main.require(with_terms and linked, "Empty Exomiser tables in " + str(folder))
    return linked, with_terms


def prefixes(diseases):
    return ";".join("%s:%d" % item for item in sorted(Counter(value.split(":")[0] for value in diseases).items()))


def exomiser_class(profile, phenotype, own):
    """Exomiser's provenance class on the phenotype-aspect pairs of the causal gene's native human profile.

    profile: every (disease, term) pair of the profile; phenotype: those of the phenotype aspect; own: those of
    them supported only by the patient's publication. A gene without a profile has no association. An empty set
    is never "all exclusive": a profile without a phenotype-aspect pair, or without an exclusive one, has no
    exclusive support.
    """
    main.require(own <= phenotype <= profile, "Inconsistent profile pairs")
    if not profile:
        return "no_association_final"
    if not own:
        return "no_exclusive_support"
    return "all_exclusive" if own == phenotype else "some_exclusive"


# ---------------------------------------------------------------- the four systems

def acquired(materials):
    record = main.read_json(Path(materials) / "originals.json")
    main.require(record["status"] == "passed", "The original files were not all acquired")
    release = {(row["system"], row["state"]): row["release"] for row in record["states"]}
    for name, entry in record["files"].items():
        main.require(entry["equals_the_run_record"] and main.sha(Path(materials) / "originals" / name) == entry["sha256"],
                     "An original file is not the one the temporal run consumed: " + name)
    return release, main.sha(Path(materials) / "originals.json")


def profile_system(root, materials, system, pairs, release):
    """Phrank and Phen2Disease: the run's audit gives the final class; the baseline lookup is on the original gene file."""
    folder = Path(root) / "results/source-proof/profiles"
    report = main.read_json(folder / "verification.json")
    path = folder / ("cases-%s.csv" % system)
    main.require(report["status"] == "passed" and main.sha(path) == report["outputs"][path.name], "Changed source audit: " + system)
    audit = pd.read_csv(path, keep_default_na=False, float_precision="round_trip", low_memory=False).set_index("patient_id")
    main.require(audit.index.is_unique and set(audit.index) == set(pairs.patient_id), "Audit and cohort differ: " + system)
    witnesses = pd.read_csv(folder / "annotation-witnesses.csv", keep_default_na=False, dtype=str)
    cited = defaultdict(lambda: defaultdict(int))
    for row in witnesses.itertuples():
        for source in row.recorded_support.split(";"):
            if source != row.owner:
                cited[row.ncbi_gene_id][source] += 1
    files, rows = {}, []
    for row in pairs.itertuples():
        state = row.dataset_id_baseline
        name = release[(system, state)]
        if name not in files:
            files[name] = gene_file(Path(materials) / "originals" / name / "genes_to_phenotype.txt")
        identifiers, by_symbol, layout = files[name]
        gene = gene_id(row.entrez_id)
        held = audit.loc[row.patient_id]
        main.require(gene_id(held.gene_id) == gene and held.publication_cluster == row.publication_cluster, "Audit row of another case: " + row.patient_id)
        diagnostics = json.loads(row.diagnostics_baseline)
        symbols = {value for value in (diagnostics["expected_gene"].get("symbol"), diagnostics["expected_gene"].get("source_symbol")) if value}
        present = gene in identifiers
        rows.append(dict(system=system, patient_id=row.patient_id, publication=row.publication_cluster, gene_id=gene,
            baseline_state=state, baseline_source=name, baseline_source_layout=layout,
            snapshot_annotated=present, tool_visible_annotated=row.outcome_baseline == "ranked",
            symbol_under_another_identifier=(not present) and any(by_symbol.get(symbol) for symbol in symbols),
            baseline_outcome=row.outcome_baseline, baseline_top1=row.top1_credit_baseline, final_top1=row.top1_credit_latest,
            final_class=FINAL_LABEL[held.category], final_class_detail=held.category,
            final_associations=int(held.annotation_rows), final_exclusive=int(held.own_only_rows),
            final_mixed_own=int(cited[gene].get(row.publication_cluster, 0)), snapshot_detail=""))
    return rows, {"audit_cases_sha256": main.sha(path), "baseline_releases_read": len(files)}


def lirical_system(root, materials, pairs, release):
    folder = Path(root) / "results/source-components/lirical"
    report = main.read_json(folder / "verification.json")
    main.require(report["status"] == "passed", "Unverified LIRICAL components")
    states = {}
    for state in report["snapshots"]:
        path = folder / state["dataset_id"] / "cases.csv"
        main.require(main.sha(path) == state["outputs"]["cases.csv"], "Changed LIRICAL component record")
        states[state["dataset_id"]] = pd.read_csv(path, keep_default_na=False, float_precision="round_trip", dtype={"gene_id": str}).set_index("patient_id")
    final_state = pairs.dataset_id_latest.unique()
    main.require(len(final_state) == 1, "Ambiguous final state")
    final = states[final_state[0]]
    main.require(set(final.index) == set(pairs.patient_id), "LIRICAL component cohort differs")
    snapshots, rows = {}, []
    for row in pairs.itertuples():
        state = row.dataset_id_baseline
        held = states[state].loc[row.patient_id]
        main.require(str(held.baseline_cell) == "True", "Not the baseline row of the component record: " + row.patient_id)
        name = release[("lirical", state)]
        if name not in snapshots:
            snapshots[name] = lirical_snapshot(Path(materials) / "originals" / name)
        linked, positive = snapshots[name]
        gene = gene_id(held.gene_id)
        diseases = linked.get(gene, set())
        annotated = diseases & positive
        end = final.loc[row.patient_id]
        main.require(end.publication == row.publication_cluster and gene_id(end.gene_id) == gene, "Component row of another case: " + row.patient_id)
        rows.append(dict(system="lirical", patient_id=row.patient_id, publication=row.publication_cluster, gene_id=gene,
            baseline_state=state, baseline_source=name, baseline_source_layout="genes_to_disease+phenotype.hpoa",
            snapshot_annotated=bool(annotated), tool_visible_annotated=int(held.source_assertions) > 0,
            symbol_under_another_identifier=False,
            baseline_outcome=row.outcome_baseline, baseline_top1=row.top1_credit_baseline, final_top1=row.top1_credit_latest,
            final_class=FINAL_LABEL[end.category], final_class_detail=end.category,
            final_associations=int(end.source_assertions), final_exclusive=int(end.exclusive_source_assertions),
            final_mixed_own=int(end.any_source_assertions) - int(end.exclusive_source_assertions),
            snapshot_detail="linked " + prefixes(diseases) + " | with positive rows " + prefixes(annotated)))
    return rows, {"component_report_sha256": main.sha(folder / "verification.json"), "baseline_releases_read": len(snapshots)}


def exomiser_system(root, materials, pairs, statuses):
    import exomiser_components  # the run's own reader of profile exports and annotation files
    folder = Path(root) / "results/source-components/exomiser"
    report = main.read_json(folder / "verification.json")
    main.require(report["status"] == "passed" and report["scope"] == "all_evaluated_releases", "Unverified Exomiser components")
    states, sources = {}, {}
    for state in report["snapshots"]:
        path = folder / state["dataset_id"] / "cases.csv"
        main.require(main.sha(path) == state["outputs"]["cases.csv"], "Changed Exomiser component record")
        states[state["dataset_id"]] = pd.read_csv(path, keep_default_na=False, float_precision="round_trip", dtype={"gene_id": str}).set_index("patient_id")
        sources[state["dataset_id"]] = state["source"]
    component = {}
    for row in statuses.itertuples():
        held = [item["component"] for item in json.loads(row.status)["acquisition"]["archives"] if item["component"].endswith("_phenotype")]
        main.require(len(held) == 1, "Ambiguous phenotype component of " + row.dataset_id)
        component[row.dataset_id] = held[0]
    tables = main.read_json(Path(materials) / "exomiser-tables" / "verification.json")
    main.require(tables["status"] == "passed" and tables["scope"] == "all components the temporal run consumed", "The table export is not the complete one")
    final_state = pairs.dataset_id_latest.unique()
    main.require(len(final_state) == 1, "Ambiguous final state")
    final_state = final_state[0]
    final = states[final_state]
    main.require(set(final.index) == set(pairs.patient_id), "Exomiser component cohort differs")
    # Definition b: the provenance class on phenotype-aspect pairs, from the run's profile export of the final
    # component and the annotation file its provider declares, read by the run's own function.
    source = sources[final_state]
    main.require(source["status"] == "declared_source_acquired", "The final Exomiser release has no declared annotation source")
    pins = main.read_json(Path("/opt/analysis/exomiser-source-pins.json"))
    pin = pins[component[final_state]]
    annotation = Path(materials) / "originals" / ("v" + pin["hpo_annotation_date"]) / "phenotype.hpoa"
    main.require(main.sha(annotation) == pin["sha256"] == source["sha256"], "The annotation file is not the one pinned and declared for the final release")
    export = folder / "resources" / component[final_state] / "native-human-profiles.tsv"
    main.require(main.sha(export) == main.read_json(folder / final_state / "verification.json")["native_profile_sha256"], "Changed profile export")
    profiles, support, aspects = exomiser_components.source_profiles(export, annotation)
    snapshots, rows = {}, []
    for row in pairs.itertuples():
        state = row.dataset_id_baseline
        held = states[state].loc[row.patient_id]
        name = component[state]
        if name not in snapshots:
            snapshots[name] = exomiser_snapshot(Path(materials) / "exomiser-tables" / name)
        linked, with_terms = snapshots[name]
        gene = gene_id(held.gene_id)
        diseases = linked.get(gene, set())
        annotated = diseases & with_terms
        end = final.loc[row.patient_id]
        main.require(end.publication == row.publication_cluster and gene_id(end.gene_id) == gene, "Component row of another case: " + row.patient_id)
        profile = profiles[gene]
        phenotype = {pair for pair in profile if "P" in aspects.get(pair, ())}
        own = {pair for pair in phenotype if support.get(pair) == {row.publication_cluster}}
        mixed = {pair for pair in phenotype if row.publication_cluster in support.get(pair, set())} - own
        # The run's own counts are the check on this reading of the same two files.
        main.require(len(profile) == int(end.native_profile_pairs) and len(own) == int(end.exclusive_source_pairs)
                     and len(mixed) == int(end.mixed_source_pairs), "Profile pairs differ from the run's component record: " + row.patient_id)
        label = exomiser_class(profile, phenotype, own)
        rows.append(dict(system="exomiser", patient_id=row.patient_id, publication=row.publication_cluster, gene_id=gene,
            baseline_state=state, baseline_source=name, baseline_source_layout="DISEASE+DISEASE_HP",
            snapshot_annotated=bool(annotated), tool_visible_annotated=int(held.native_profile_pairs) > 0,
            symbol_under_another_identifier=False,
            baseline_outcome=row.outcome_baseline, baseline_top1=row.top1_credit_baseline, final_top1=row.top1_credit_latest,
            final_class=label, final_class_detail="profile pairs %d, phenotype-aspect pairs %d" % (len(profile), len(phenotype)),
            final_associations=len(phenotype), final_exclusive=len(own), final_mixed_own=len(mixed),
            snapshot_detail="linked " + prefixes(diseases) + " | with terms " + prefixes(annotated)))
    return rows, {"component_report_sha256": main.sha(folder / "verification.json"), "table_export_sha256": main.sha(Path(materials) / "exomiser-tables" / "verification.json"),
                  "final_annotation_sha256": pin["sha256"], "baseline_components_read": len(snapshots)}


# ---------------------------------------------------------------- tables

def status_of(flag):
    return STATUSES[1] if flag else STATUSES[0]


def tabulate(cases, system):
    counts, checks = [], {}
    for definition in DEFINITIONS:
        column = cases[definition + "_annotated"].map(status_of)
        grid = Counter(zip(column, cases.final_class))
        for status in STATUSES:
            for label in CLASSES:
                counts.append(dict(system=system, baseline_definition=definition, baseline_status=status, final_class=label,
                                   patients=grid.get((status, label), 0)))
        # Recombination in the observed data: the cells give back both margins and the cohort.
        main.require(sum(grid.values()) == len(cases), "Cells do not sum to the cohort")
        for status in STATUSES:
            main.require(sum(grid.get((status, label), 0) for label in CLASSES) == int(column.eq(status).sum()), "Row margin does not recombine")
        for label in CLASSES:
            main.require(sum(grid.get((status, label), 0) for status in STATUSES) == int(cases.final_class.eq(label).sum()), "Column margin does not recombine")
        checks[definition] = "cells recombine to both margins and to %d patients" % len(cases)
    return counts, checks


def account(cases, column, audit):
    """The run's accounting kernel, with the recombination also required in the observed data."""
    rows, draws = accounting(cases, column, audit)
    total = 100 * (math.fsum(cases.final_top1) - math.fsum(cases.baseline_top1)) / len(cases)
    main.require(abs(math.fsum(row["temporal_contribution_pp"] for row in rows) - total) <= 1e-9, "Observed temporal contributions do not recombine")
    main.require(abs(math.fsum(row["endpoint_contribution_pp"] for row in rows) - 100 * math.fsum(cases.final_top1) / len(cases)) <= 1e-9,
                 "Observed endpoint contributions do not recombine")
    main.require(sum(row["patients"] for row in rows) == len(cases), "Observed groups do not recombine")
    return rows, draws


def run(root, materials, output):
    root, materials, output = Path(root), Path(materials), Path(output)
    output.mkdir(parents=True, exist_ok=True)
    release, originals = acquired(materials)
    inputs, details, tables, pairs_of = {"originals_record_sha256": originals}, {}, defaultdict(list), {}
    everyone = []
    for system in main.SYSTEMS:
        stores = list((root / "results/native/main" / system).glob("*/results.sqlite"))
        main.require(len(stores) == 1, "Ambiguous native run: " + system)
        pairs, _, _, _, statuses, hashes = main.read_native(stores[0].parent, system)
        inputs[system] = hashes
        pairs_of[system] = pairs
        if system in ("phrank", "phen2disease"):
            rows, detail = profile_system(root, materials, system, pairs, release)
        elif system == "lirical":
            rows, detail = lirical_system(root, materials, pairs, release)
        else:
            rows, detail = exomiser_system(root, materials, pairs, statuses)
        cases = pd.DataFrame(rows).sort_values("patient_id").reset_index(drop=True)
        main.require(len(cases) == len(pairs) and cases.patient_id.is_unique, "Incomplete case table: " + system)
        details[system] = dict(detail, patients=len(cases))
        main.save_csv(output / ("cases-%s.csv" % system), cases)
        counts, checks = tabulate(cases, system)
        tables["crosstab"].extend(counts)
        details[system]["recombination"] = checks
        # Accounting by the provenance class alone, by each baseline status alone, and by their combination.
        summary, draws = account(cases, "final_class", system + ":final_class")
        tables["accounting"].extend(dict(row, system=system, baseline_definition="", draws_sha256=draws) for row in summary)
        for definition in DEFINITIONS:
            held = cases.assign(baseline_status=cases[definition + "_annotated"].map(status_of))
            held["cell"] = held.baseline_status + " | " + held.final_class
            for column in ("baseline_status", "cell"):
                summary, draws = account(held, column, "%s:%s:%s" % (system, definition, column))
                tables["accounting"].extend(dict(row, system=system, baseline_definition=definition, draws_sha256=draws) for row in summary)
        # Information-loss test and the itemized differences between the two readings of the baseline.
        grid = Counter(zip(cases.snapshot_annotated, cases.tool_visible_annotated, cases.baseline_outcome))
        tables["information-loss"].extend(dict(system=system, snapshot_annotated=key[0], tool_visible_annotated=key[1], baseline_outcome=key[2], patients=value)
                                          for key, value in sorted(grid.items()))
        differing = cases[cases.snapshot_annotated.ne(cases.tool_visible_annotated) | cases.symbol_under_another_identifier]
        tables["differences"].extend(differing[["system", "patient_id", "publication", "gene_id", "baseline_state", "baseline_source",
            "snapshot_annotated", "tool_visible_annotated", "symbol_under_another_identifier", "baseline_outcome", "snapshot_detail"]].to_dict("records"))
        # Reference-level rule: the own publication is cited, but never as the sole support of an association.
        mixed = cases[cases.final_exclusive.eq(0) & cases.final_mixed_own.gt(0)]
        tables["reference-level"].extend(dict(system=system, final_class=label, patients=int(mixed.final_class.eq(label).sum())) for label in CLASSES)
        everyone.append(cases)
    # Between-tool set: patients paired in all four stores and unannotated, on the snapshot, at all four baselines.
    shared = set.intersection(*(set(frame.patient_id) for frame in everyone))
    flags = {frame.system.iloc[0]: frame.set_index("patient_id").snapshot_annotated for frame in everyone}
    never = sorted(patient for patient in shared if not any(bool(flags[system].loc[patient]) for system in main.SYSTEMS))
    between = []
    for system in main.SYSTEMS:
        for label, members in (("shared_cohort", sorted(shared)), ("shared_cohort_unannotated_at_all_four_baselines", never)):
            subset = pairs_of[system][pairs_of[system].patient_id.isin(members)]
            if subset.publication_cluster.nunique() > 1:
                between.extend(main.summarize(subset, system, label))
            else:
                between.append(dict(system=system, subset=label, n=len(subset), status="insufficient_publication_clusters"))
    tables["between-tool"] = between
    main.save_csv(output / "shared-unannotated-patients.csv", [dict(patient_id=patient) for patient in never])
    for name, rows in tables.items():
        main.save_csv(output / (name + ".csv"), rows)
    report = dict(status="passed", inputs=inputs, details=details,
        shared_cohort_patients=len(shared), shared_cohort_unannotated_at_all_four_baselines=len(never),
        outputs={path.name: main.sha(path) for path in sorted(output.glob("*.csv"))},
        code_sha256=main.sha(Path(__file__)), executions_performed=0,
        definitions=dict(baseline_snapshot="A phenotype association is linked to the causal gene in the original files of the patient's baseline state.",
            baseline_tool_visible="The system's configuration read such an association at that state, by the temporal run's own records.",
            provenance_class="Defined at the final resource state by the temporal run's source audit; for Exomiser on phenotype-aspect pairs.",
            no_association_final="The causal gene has no association at the final release."),
        interpretation="Descriptive accounting in groups defined at two different states. A baseline-defined group and a final-defined group are "
                       "never presented as one paired temporal effect. No resource was changed and nothing was ranked.")
    main.save_json(output / "verification.json", report)
    return report


def verify(root, materials, output):
    expected = main.read_json(Path(output) / "verification.json")
    main.require({path.name: main.sha(path) for path in Path(output).glob("*.csv")} == expected["outputs"], "Analysis C outputs changed")
    with tempfile.TemporaryDirectory() as scratch:
        actual = run(root, materials, Path(scratch) / "output")
    main.require(actual == expected, "Analysis C differs on regeneration")
    return dict(status="passed", recalculated_files=len(expected["outputs"]))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--root", type=Path, default=Path("/repository"))
    parser.add_argument("--materials", type=Path, default=Path("/materials"))
    parser.add_argument("--output", type=Path, default=Path("/output/analysis-c"))
    parser.add_argument("--verify", action="store_true")
    arguments = parser.parse_args()
    result = (verify if arguments.verify else run)(arguments.root, arguments.materials, arguments.output)
    print(json.dumps({key: result[key] for key in result if key in ("status", "recalculated_files", "shared_cohort_patients", "shared_cohort_unannotated_at_all_four_baselines")}))
