"""Layer 2, Analysis E: the remaining post-sealing tables.

  between-tool.csv        the identical patients of all four systems: accuracy
                          of each system and the difference between every two
                          systems, at the historical baseline and at the final
                          release, with paired publication-cluster intervals;
                          the same for the patients unannotated, on the
                          snapshot, at all four baselines (Analysis C)
  complement.csv          per system: patients with and without exclusive
                          own-publication support at the final release
  transitions.csv         per system, the resource step that ends in February
                          2026 and the one after it: release identifiers,
                          annotation counts, cases, credit gained and lost,
                          candidate entries, file layouts
  control-matrix.csv      systems against controls: which control was
                          evaluated for which system, and where its result is

Nothing is ranked. Inputs are the temporal run's verified analysis outputs
(--root), Analysis C's output (--analysis-c) and the layer's materials
(--materials). The intervals use the temporal analysis's own routine and seed
policy (fresh_analysis.interval) and the run's accounting kernel
(proof_stats.accounting).
"""
import argparse
import csv
import json
import math
import sqlite3
import sys
import tempfile
from contextlib import closing
from itertools import combinations
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, "/opt/analysis")
sys.path.insert(0, "/opt/audit")
sys.path.insert(0, "/app")
sys.path.insert(0, str(Path(__file__).resolve().parent))

import fresh_analysis as main
from proof_stats import accounting

import analysis_c

STATES = (("historical", "baseline"), ("final", "latest"))
EXCLUSIVE = ("all_exclusive", "some_exclusive")


def checked(folder, record="verification.json"):
    receipt = main.read_json(Path(folder) / record)
    main.require(receipt["status"] == "passed", "Unverified input: " + str(folder))
    for name, digest in receipt["outputs"].items():
        main.require(main.sha(Path(folder) / name) == digest, "Changed input: %s/%s" % (folder, name))
    return receipt


def between_tools(pairs, members, label):
    """Accuracy of each system and paired differences between systems on one fixed set of patients."""
    members = sorted(members)
    frames = {system: pairs[system].set_index("patient_id").loc[members] for system in main.SYSTEMS}
    clusters = frames[main.SYSTEMS[0]].publication_cluster
    for system in main.SYSTEMS:
        main.require(frames[system].publication_cluster.equals(clusters), "A patient has different publications in two systems")
    rows = []
    for state, side in STATES:
        credit = {system: np.column_stack([frames[system]["top%d_credit_%s" % (k, side)].to_numpy(dtype=float) for k in main.KS]) for system in main.SYSTEMS}
        for system in main.SYSTEMS:
            for index, k in enumerate(main.KS):
                rows.append(dict(subset=label, state=state, comparison="accuracy", system_a=system, system_b="", top_k=k, n=len(members),
                                 publications=int(clusters.nunique()), a_percent=100 * credit[system][:, index].mean(), b_percent=None,
                                 difference_pp=None, ci_low_pp=None, ci_high_pp=None))
        for first, second in combinations(main.SYSTEMS, 2):
            difference = credit[first] - credit[second]
            low, high, publications = main.interval(difference, clusters.to_numpy(), "between-tool\n%s\n%s\n%s\n%s\n%s" % (label, state, first, second, "\n".join(members)))
            for index, k in enumerate(main.KS):
                rows.append(dict(subset=label, state=state, comparison="difference", system_a=first, system_b=second, top_k=k, n=len(members),
                                 publications=publications, a_percent=100 * credit[first][:, index].mean(), b_percent=100 * credit[second][:, index].mean(),
                                 difference_pp=100 * difference[:, index].mean(), ci_low_pp=float(low[index]), ci_high_pp=float(high[index])))
    return rows


def complement(cases, system):
    """Patients with exclusive own-publication support at the final release, and the exact complement."""
    held = cases.assign(support=np.where(cases.final_class.isin(EXCLUSIVE), "exclusive_own_publication_support",
                                        "no_exclusively_own_publication_supported_association_identified"))
    rows, draws = analysis_c.account(held, "support", system + ":support")
    return [dict(row, system=system, whole_cohort_n=len(cases), draws_sha256=draws) for row in rows]


def february(transitions):
    """The step whose endpoint lies in February 2026, and the step that follows it."""
    ordered = sorted(transitions.to_dict("records"), key=lambda row: row["endpoint"])
    hits = [index for index, row in enumerate(ordered) if row["endpoint"].startswith("2026-02")]
    main.require(hits, "No resource step ends in February 2026")
    chosen = [dict(ordered[hits[0]], step="into_february_2026")]
    following = [row for row in ordered[hits[0] + 1:] if not (row["gained"] == 0 and row["lost"] == 0)]
    if following:
        chosen.append(dict(following[0], step="first_changing_step_after"))
    return chosen


def state_records(root, system):
    """Per data state of a system: the identifiers and counts its own records give for the annotation resource."""
    stores = list((Path(root) / "results/native/main" / system).glob("*/results.sqlite"))
    main.require(len(stores) == 1, "Ambiguous native run: " + system)
    records = {}
    manifest = main.read_json(stores[0].parent / "manifest.json")
    releases = {interval["id"]: interval.get("release") or interval.get("hpo", {}).get("id")
                for interval in manifest["freeze"]["provenance"].get("datasets", {}).get("intervals", [])}
    with closing(sqlite3.connect("file:" + stores[0].as_posix() + "?mode=ro", uri=True)) as connection:
        for dataset, status in connection.execute("SELECT dataset_id, status FROM datasets"):
            state = json.loads(status)
            if system in ("phrank", "phen2disease"):
                annotations = state["provenance"]["annotations"]
                records[dataset[-10:]] = dict(state=dataset, release=releases[dataset], layout=annotations.get("layout"),
                                              annotation_rows=annotations.get("source_rows"), candidate_genes=annotations.get("candidate_genes"),
                                              note="rows of genes_to_phenotype.txt; candidate genes as normalized by the arm")
            elif system == "lirical":
                links = state["provenance"]["genes_to_disease.txt"]
                records[dataset[-10:]] = dict(state=dataset, release=releases[dataset], layout=links.get("operation"), annotation_rows=links.get("omim_associations"),
                                              candidate_genes=None, note="OMIM gene-disease associations read by the configuration; %s other rows not read" % links.get("excluded_non_omim_rows"))
            else:
                held = [item["component"] for item in state["acquisition"]["archives"] if item["component"].endswith("_phenotype")]
                main.require(len(held) == 1, "Ambiguous phenotype component of " + dataset)
                export = main.read_json(Path(root) / "results/source-components/exomiser/resources" / held[0] / "export.json")
                records[dataset[-10:]] = dict(state=dataset, release=held[0], layout=Path(export["identity"]["resource"]["member"]).suffixes[-2] + ".db",
                                              annotation_rows=export["model_digest"]["phenotype_terms"], candidate_genes=None,
                                              note="phenotype terms of the %d native human gene-disease models" % export["model_digest"]["models"])
    return records


def control_matrix(root, removal, analysis_c_report):
    """Which control was evaluated for which system. A cell is filled only from a file that exists and names the system."""
    checks = Path(root) / "results/release-checks"
    established = pd.read_csv(checks / "established/established-evidence.csv", keep_default_na=False)
    rows = []
    for system in main.SYSTEMS:
        supporting = checks / "main" / system / "supporting"
        sensitivity = pd.read_csv(supporting / "sensitivity-estimates.csv", keep_default_na=False)
        compatible = pd.read_csv(supporting / "phenotype-compatibility.csv", keep_default_na=False)
        cells = {
            "phenotype_compatibility_restriction": ("evaluated" if sensitivity.subset.isin(["no_missing_terms_both", "no_missing_or_mapped_terms_both"]).any()
                                                    else "recorded per patient, no restricted estimate" if len(compatible) else "not evaluated",
                                                    "release-checks/main/%s/supporting/sensitivity-estimates.csv" % system),
            "established_association_split": ("evaluated" if established.system.eq(system).any() else "not evaluated",
                                              "release-checks/established/established-evidence.csv"),
            "series_recency": ("evaluated" if sensitivity.subset.eq("baseline_within_90_days").any() else "not evaluated",
                               "release-checks/main/%s/supporting/sensitivity-estimates.csv" % system),
            "original_baseline_file_lookup": ("evaluated, human-phenotype channel only" if system == "exomiser" else "evaluated",
                                              "layer 2, analysis-c/cases-%s.csv" % system),
            "source_removal": (("sealed execution of this study" if removal else "not available to this program") if system == "phrank" else "not performed in this study",
                               "removal execution, tables/removal-summary.csv" if system == "phrank" else ""),
            "concordance_with_public_outputs": ("layer 2, Analysis D (separate program)" if system == "exomiser" else "not performed in this study", ""),
        }
        main.require(system in analysis_c_report["details"], "Analysis C does not cover " + system)
        rows.extend(dict(control=control, system=system, status=status, source=source) for control, (status, source) in cells.items())
    return rows


def run(root, materials, analysis, removal, output):
    root, analysis, output = Path(root), Path(analysis), Path(output)
    output.mkdir(parents=True, exist_ok=True)
    report_c = checked(analysis)
    main_report = checked(root / "results/release-checks/main", "fresh-analysis-verification.json")
    supplement_report = checked(root / "results/release-checks/supplement")
    pairs, cases = {}, {}
    for system in main.SYSTEMS:
        pairs[system] = pd.read_csv(root / "results/release-checks/main" / system / "pairs.csv", keep_default_na=False, float_precision="round_trip", low_memory=False)
        cases[system] = pd.read_csv(analysis / ("cases-%s.csv" % system), keep_default_na=False, float_precision="round_trip", dtype={"gene_id": str})
        main.require(set(cases[system].patient_id) == set(pairs[system].patient_id), "Analysis C and the main analysis cover different patients: " + system)
    shared = set(main.read_json(root / "results/release-checks/main/shared-patients.json"))
    main.require(shared == set.intersection(*(set(frame.patient_id) for frame in pairs.values())), "The shared cohort is not the intersection of the four cohorts")
    never = set(pd.read_csv(analysis / "shared-unannotated-patients.csv").patient_id)
    main.require(never <= shared and len(never) == report_c["shared_cohort_unannotated_at_all_four_baselines"], "Unexpected set of Analysis C")
    tables = {"between-tool": between_tools(pairs, shared, "shared_cohort") + between_tools(pairs, never, "shared_cohort_unannotated_at_all_four_baselines"),
              "complement": [row for system in main.SYSTEMS for row in complement(cases[system], system)]}
    steps = []
    for system in main.SYSTEMS:
        transitions = pd.read_csv(root / "results/release-checks/supplement" / system / "adjacent-transitions.csv", keep_default_na=False, float_precision="round_trip")
        records = state_records(root, system)
        count = lambda value: "" if value is None else str(int(value))     # a count the records do not hold stays empty, never zero
        for row in february(transitions):
            before, after = records[row["previous"]], records[row["endpoint"]]
            steps.append(dict(system=system, step=row["step"], previous_state=before["state"], endpoint_state=after["state"],
                              previous_release=before["release"] or "", endpoint_release=after["release"] or "",
                              previous_annotation_count=count(before["annotation_rows"]), endpoint_annotation_count=count(after["annotation_rows"]),
                              previous_candidate_genes=count(before["candidate_genes"]), endpoint_candidate_genes=count(after["candidate_genes"]),
                              previous_layout=before["layout"] or "", endpoint_layout=after["layout"] or "",
                              cases=int(row["cases"]), gained_credit=int(row["gained"]), lost_credit=int(row["lost"]),
                              contribution_pp=float(row["contribution_pp"]), candidate_entries=int(row["candidate_entries"]),
                              annotation_count_is=after["note"]))
    tables["transitions"] = steps
    removal_done = False
    if removal is not None:
        record = main.read_json(Path(removal) / "output/execution.json")
        verification = main.read_json(Path(removal) / "verification/removal-verification.json")
        removal_done = record["status"] == "sealed_execution_complete" and verification["status"] == "verified" and verification["sealed"] is True
        main.require(removal_done, "The removal execution given is not sealed, complete and verified")
    tables["control-matrix"] = control_matrix(root, removal_done, report_c)
    for name, rows in tables.items():
        main.save_csv(output / (name + ".csv"), rows)
    report = dict(status="passed", code_sha256=main.sha(Path(__file__)), executions_performed=0,
        inputs=dict(analysis_c=main.sha(analysis / "verification.json"), main=main.sha(root / "results/release-checks/main/fresh-analysis-verification.json"),
                    supplement=main.sha(root / "results/release-checks/supplement/verification.json"),
                    removal_execution=main.sha(Path(removal) / "output/execution.json") if removal is not None else None),
        shared_cohort_patients=len(shared), shared_cohort_unannotated_at_all_four_baselines=len(never),
        outputs={path.name: main.sha(path) for path in sorted(output.glob("*.csv"))},
        interpretation="Between-tool differences are paired within patient and resampled by publication. A difference at the historical baseline compares "
                       "systems at their own, differently dated baseline states. Complement groups are defined at the final release. Nothing was ranked.")
    main.save_json(output / "verification.json", report)
    return report


def verify(root, materials, analysis, removal, output):
    expected = main.read_json(Path(output) / "verification.json")
    main.require({path.name: main.sha(path) for path in Path(output).glob("*.csv")} == expected["outputs"], "Analysis E outputs changed")
    with tempfile.TemporaryDirectory() as scratch:
        actual = run(root, materials, analysis, removal, Path(scratch) / "output")
    main.require(actual == expected, "Analysis E differs on regeneration")
    return dict(status="passed", recalculated_files=len(expected["outputs"]))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--root", type=Path, default=Path("/repository"))
    parser.add_argument("--materials", type=Path, default=Path("/materials"))
    parser.add_argument("--analysis-c", type=Path, default=Path("/output/analysis-c"))
    parser.add_argument("--removal", type=Path, default=Path("/materials/removal-execution"), help="The sealed removal execution's directory; omit the directory to leave that cell unfilled.")
    parser.add_argument("--output", type=Path, default=Path("/output/analysis-e"))
    parser.add_argument("--verify", action="store_true")
    arguments = parser.parse_args()
    removal = arguments.removal if arguments.removal.is_dir() else None
    result = (verify if arguments.verify else run)(arguments.root, arguments.materials, arguments.analysis_c, removal, arguments.output)
    print(json.dumps({key: result[key] for key in result if key in ("status", "recalculated_files", "shared_cohort_patients")}))
