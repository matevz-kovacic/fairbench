"""Reconstruct Phrank/Phen2Disease source evidence from fresh native runs.

No expected cohort classes or outcome files are downloaded. The classifications
are calculated from original HPO files; their connection to the actual scorer
is checked against each fresh run's normalization receipts. No annotation is
removed and no source-removal effect is estimated.
"""
import argparse
import hashlib
import json
from pathlib import Path
import shutil
import sys
import tempfile

import pandas as pd

sys.path.insert(0, "/opt/analysis")
import fresh_analysis as native
from source_audit import provenance


def run(native_root, inputs, output, pin_file):
    native_root, inputs, output = (Path(p).resolve() for p in (native_root, inputs, output))
    native.require(not output.is_relative_to(inputs) and not inputs.is_relative_to(output), "Proof input/output trees overlap")
    pins = native.read_json(pin_file)
    identities = {}
    for name, expected in pins["files"].items():
        path = inputs/"hpo"/name
        native.require(native.sha(path) == expected["sha256"], "Original upstream source identity mismatch: " + name)
        identities[name] = native.sha(path)
    gene = provenance.annotation_index(inputs/"hpo")
    pairs, source_runs, receipts = {}, {}, {}
    for system in ("phrank", "phen2disease"):
        paths = list((native_root/system).glob("*/results.sqlite"))
        native.require(len(paths) == 1, "Ambiguous fresh native run: " + system)
        pair, _, _, _, datasets, hashes = native.read_native(paths[0].parent, system)
        pair = provenance.classify(pair, gene)
        pairs[system] = pair
        source_runs[system] = dict(directory=str(paths[0].parent), hashes=hashes)
        receipts[system] = [dict(dataset_id=r.dataset_id, status=json.loads(r.status)) for r in datasets.itertuples()]
    # The established verifier accepts a resource directory. Assemble only its
    # small input view in scratch; receipts come from NEW native SQLite stores,
    # never from the old author evidence package.
    with tempfile.TemporaryDirectory(prefix="fairbench-profile-proof-") as folder:
        scratch = Path(folder)
        (scratch/"hpo").mkdir()
        shutil.copyfile(inputs/"hpo/genes_to_phenotype.txt", scratch/"hpo/genes_to_phenotype.txt")
        for system, rows in receipts.items():
            native.save_json(scratch/f"snapshot-evidence-{system}.json", rows)
        verified_profiles = provenance.verify_consumed_profiles(scratch, gene)
    output.mkdir(parents=True, exist_ok=True)
    summaries, checks, exclusive = [], {}, {}
    for system, pair in pairs.items():
        rows, record = provenance.account(system, pair)
        summaries.extend(rows)
        checks[system] = record
        exclusive[system] = sorted(pair.loc[pair.category.eq("all_exclusive"), "patient_id"])
        native.save_csv(output/f"cases-{system}.csv", pair)
    native.save_csv(output/"provenance-summary.csv", summaries)
    relevant = set().union(*(set(p.gene_id) for p in pairs.values()))
    witnesses = gene[gene.ncbi_gene_id.isin(relevant)].copy()
    witnesses.insert(0,"gene_file_data_row",witnesses.index+1)
    native.save_csv(output/"annotation-witnesses.csv", witnesses)
    native.save_json(output/"all-exclusive-patients.json", exclusive)
    outputs = {p.name: native.sha(p) for p in output.iterdir() if p.is_file() and p.name != "verification.json"}
    report = dict(schema=1, status="passed", systems=checks, original_upstream_inputs=identities,
        native_runs=source_runs, rebuilt_profiles=verified_profiles,
        same_all_exclusive_patients_in_both_systems=exclusive["phrank"] == exclusive["phen2disease"],
        code_sha256=native.sha(Path(__file__)), classifier_sha256=native.sha(Path(provenance.__file__)),
        outputs=outputs, resource_rows_changed=0, new_scoring_runs=0,
        scope="Fresh Phrank/Phen2Disease source classification, consumed-profile identity and four-group accounting; Exomiser/LIRICAL native traces are separate",
        interpretation="Recorded source relationship and observed credit accounting; not a causal attribution of the accuracy change")
    native.save_json(output/"verification.json", report)
    return report


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--native-root", type=Path, default=Path("/runs"))
    parser.add_argument("--inputs", type=Path, default=Path("/proof-inputs"))
    parser.add_argument("--output", type=Path, default=Path("/output/profiles"))
    parser.add_argument("--pins", type=Path, default=Path("/opt/release/proof-upstream.json"))
    args = parser.parse_args(argv)
    result = run(args.native_root, args.inputs, args.output, args.pins)
    print(json.dumps(dict(status=result["status"], scope=result["scope"])))


if __name__ == "__main__":
    main()
