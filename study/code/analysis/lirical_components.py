"""Recompute LIRICAL source accounting and native components at every release.

Inputs are the new native SQLite store and the original public resource URLs
recorded in its frozen catalogue. Native scores and diagnostic databases remain
unchanged. Acquisitions overlap; native replay order and output order are fixed.
"""
from collections import defaultdict
import argparse
import csv
from datetime import date
import json
from pathlib import Path
import subprocess
import sys

import pandas as pd

sys.path.insert(0,"/app")
sys.path.insert(0,"/opt/analysis")
sys.path.insert(0,"/opt/audit")
from common import http, parallel_acquisition
from lirical import engine
from lirical.dataset_normalization import associations
from source_audit.provenance import reference_set
import fresh_analysis as native
from proof_stats import accounting

MATCHES = {'EXACT_MATCH','EXCLUDED_QUERY_TERM_PRESENT_IN_DISEASE',
    'EXCLUDED_QUERY_TERM_EXCLUDED_IN_DISEASE','QUERY_TERM_PRESENT_BUT_EXCLUDED_IN_DISEASE',
    'QUERY_TERM_SUBCLASS_OF_DISEASE_TERM','DISEASE_TERM_SUBCLASS_OF_QUERY'}


def source_profiles(gene_file, hpo_file):
    # Use the original normalizer's parser, including its association-type and
    # identifier checks; an independent simplified mapper could admit rows that
    # the actual native input construction rejects.
    links, _ = associations.read(gene_file)
    mapping, support, terms = defaultdict(set), defaultdict(set), defaultdict(set)
    for disease, gene, kind in links:
        mapping[gene.removeprefix("NCBIGene:")].add(disease)
    with hpo_file.open(encoding="utf-8-sig", newline="") as stream:
        for row in csv.DictReader((line for line in stream if not line.startswith("#")), delimiter="\t"):
            if row["qualifier"] or row["aspect"] != "P":
                continue
            key = row["database_id"], row["hpo_id"]
            support[key].update(reference_set(row["reference"]))
    for disease, term in support:
        terms[disease].add(term)
    return mapping, support, terms


def prepare_queries(frame, pairs, mapping, support, terms, common):
    baseline = pairs.set_index("patient_id")
    cases, queries, witnesses = [], [], {}
    for row in frame.to_dict("records"):
        pid = row["patient_id"]
        b = baseline.loc[pid]
        diag = json.loads(row["diagnostics"])
        gene, pub = str(diag["expected_gene"]["entrez_id"]), b.publication_cluster
        diseases = mapping[gene]
        profile = [(d,t) for d in sorted(diseases) for t in sorted(terms[d])]
        own = [key for key in profile if support[key] == {pub}]
        any_own = [key for key in profile if pub in support[key]]
        witnesses[pid] = {key: support[key] == {pub} for key in any_own}
        category = ("no_mapped_disease" if not diseases else "no_phenotype_assertions" if not profile else
                    "all_exclusive" if len(own) == len(profile) else "some_exclusive" if own else "none_exclusive_recorded")
        presence = ("unresolved_no_profile" if not profile else "exclusive_support_present" if own else
                    "mixed_own_support_only" if any_own else "no_own_publication_recorded")
        cases.append(dict(patient_id=pid,publication=pub,gene_id=gene,dataset_id=row["dataset_id"],
            category=category,support_presence=presence,source_assertions=len(profile),
            exclusive_source_assertions=len(own),any_source_assertions=len(any_own),
            baseline_top1=b.top1_credit_baseline,final_top1=row["top1_credit"],
            baseline_cell=row["dataset_id"] == b.dataset_id_baseline,common_cohort=pid in common))
        query = diag["native_inputs"]
        for disease in sorted(diseases):
            for sign,key in (("observed","observedPhenotypicFeatures"),("excluded","excludedPhenotypicFeatures")):
                native.require(key in query, "Native input does not record both phenotype signs")
                for term in sorted(set(query[key])):
                    queries.append((pid,disease,sign,term))
    native.require(len(set(queries)) == len(queries), "Duplicate signed component query")
    return pd.DataFrame(cases), queries, witnesses


def native_replay(runtime, paths, queries, folder, source):
    folder.mkdir(parents=True,exist_ok=True)
    query_path, result = folder/"queries.tsv", folder/"native-components.tsv"
    with query_path.open("w",encoding="utf-8",newline="") as stream:
        csv.writer(stream,delimiter="\t",lineterminator="\n").writerows(queries)
    libraries = native.read_json(runtime.manifest)["libraries"]
    identity = dict(inputs={n:native.sha(p) for n,p in paths.items()},queries=native.sha(query_path),
                    java_source=native.sha(source),libraries=libraries)
    receipt = folder/"native-components.json"
    if receipt.exists():
        record=native.read_json(receipt)
        native.require(record["inputs"] == identity and result.is_file()
                       and native.sha(result) == record["output_sha256"], "Changed component run; use a fresh output directory")
    else:
        command=["java","-Xmx3g","-cp",runtime.classpath,str(source),str(paths["hp.json"]),
                 str(paths["phenotype.hpoa"]),str(query_path),str(result)]
        with (folder/"native.log").open("wb") as log:
            subprocess.run(command,stdout=log,stderr=subprocess.STDOUT,check=True,timeout=7200)
        native.require(result.is_file(),"Native component output missing")
        native.save_json(receipt,dict(status="passed",inputs=identity,output_sha256=native.sha(result),command=command))
    components=pd.read_csv(result,sep="\t",keep_default_na=False,float_precision="round_trip")
    keys=["patient_id","disease_id","query_sign","query_hpo_id"]
    native.require(not components.duplicated(keys).any() and set(map(tuple,components[keys].values)) == set(queries),
                   "Incomplete native component query coverage")
    return components


def run(native_root, work, output, *, final_only=False):
    roots=list((Path(native_root)/"lirical").glob("*/results.sqlite"))
    native.require(len(roots)==1,"Ambiguous fresh LIRICAL run")
    directory=roots[0].parent
    pairs,records,_,_,statuses,input_hashes=native.read_native(directory,"lirical")
    freeze=native.read_json(directory/"manifest.json")["freeze"]["provenance"]
    resources=freeze["datasets"]["resources"]
    runtime=engine.initialize(date.fromisoformat(freeze["study_date"]),Path(work)/"runtime",resources)
    current=native.read_json(runtime.manifest)
    native.require(current["distribution"]["sha256"]==freeze["engine"]["distribution"]["sha256"],
                   "Proof engine differs from primary native engine")
    state={r.dataset_id:json.loads(r.status) for r in statuses.itertuples()}
    intervals={r["id"]:r for r in freeze["datasets"]["intervals"]}
    common=set.intersection(*(set(f.patient_id) for _,f in records.groupby("dataset_id")))
    keys=sorted(set(records.dataset_id))
    if final_only:
        keys=list(pairs.dataset_id_latest.unique())
    wanted={}
    for key in keys:
        for name in ("hp.json","phenotype.hpoa","genes_to_disease.txt"):
            checksum=state[key]["provenance"][name]["source"]["sha256"]
            pin=intervals[key]["hpo"]["resources"][name]
            native.require(not pin.get("sha256") or pin["sha256"]==checksum,"Catalogue and consumed source differ")
            wanted[(checksum,name)]=dict(url=pin["url"],sha256=checksum)

    def acquire(item):
        (checksum,name), pin=item
        target=Path(work)/"inputs"/(checksum+"-"+name)
        target.parent.mkdir(parents=True,exist_ok=True)
        path=http.download_file(pin["url"],target,expected_sha256=checksum)
        return (checksum,name),path

    acquired=dict(parallel_acquisition.ordered(acquire,list(wanted.items())))
    source=Path(__file__).with_name("LiricalPhenotypeComponents.java")
    completed=[]
    for key in keys:
        paths={name:acquired[(state[key]["provenance"][name]["source"]["sha256"],name)]
               for name in ("hp.json","phenotype.hpoa","genes_to_disease.txt")}
        mapping,support,terms=source_profiles(paths["genes_to_disease.txt"],paths["phenotype.hpoa"])
        frame=records[records.dataset_id.eq(key)]
        cases,queries,witnesses=prepare_queries(frame,pairs,mapping,support,terms,common)
        folder=Path(output)/key
        components=native_replay(runtime,paths,queries,folder,source)
        linked=[]
        for row in components.to_dict("records"):
            pair=(row["disease_id"],row["matching_hpo_id"])
            if row["match_type"] not in MATCHES or pair not in witnesses[row["patient_id"]]:
                continue
            linked.append(dict(**row,exclusive=witnesses[row["patient_id"]][pair],
                               recorded_support=";".join(sorted(support[pair]))))
        native.save_csv(folder/"native-source-witnesses.csv",linked)
        native.save_csv(folder/"cases.csv",cases)
        summaries=[]
        for cohort,subset in (("observed_at_release",cases),("common_observed_cohort",cases[cases.common_cohort])):
            if subset.empty:
                continue
            for column in ("category","support_presence"):
                rows,draws=accounting(subset,column,key)
                summaries.extend(dict(**r,cohort=cohort,cohort_n=len(subset),draws_sha256=draws) for r in rows)
        native.save_csv(folder/"summary.csv",summaries)
        report=dict(status="passed",dataset_id=key,patients=len(cases),native_queries=len(queries),
            own_source_patients=sum(bool(v) for v in witnesses.values()),
            exclusive_native_witness_patients=len({r["patient_id"] for r in linked if r["exclusive"]}),
            inputs={n:native.sha(p) for n,p in paths.items()},
            outputs={n:native.sha(folder/n) for n in ("cases.csv","summary.csv","native-source-witnesses.csv","native-components.tsv")},
            scope="Native signed phenotype components and recorded-support accounting; full diagnostic trace parity is checked separately")
        native.save_json(folder/"verification.json",report)
        completed.append(report)
    summary=dict(status="passed",system="lirical",scope="final" if final_only else "all_evaluated_releases",
        native_input_hashes=input_hashes,code_sha256=native.sha(Path(__file__)),snapshots=completed)
    native.save_json(Path(output)/"verification.json",summary)
    return summary


def main(argv=None):
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--native-root",type=Path,default=Path("/runs"))
    parser.add_argument("--work",type=Path,default=Path("/proof-work"))
    parser.add_argument("--output",type=Path,default=Path("/output/lirical"))
    parser.add_argument("--final-only",action="store_true")
    args=parser.parse_args(argv)
    report=run(args.native_root,args.work,args.output,final_only=args.final_only)
    print(json.dumps(dict(status=report["status"],releases=len(report["snapshots"]))))


if __name__ == "__main__":
    main()
