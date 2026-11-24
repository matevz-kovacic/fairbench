"""A small synthetic world for testing the removal stage and its verification.

Everything is synthetic. The ontology is the arm's own test ontology (one root,
two children, one grandchild of both). Four genes; untreated, genes 11, 33 and
44 carry HP:0000004. Publication 12 alone supports HP:0000004 for the diseases
of genes 11 and 44. Gene 22 carries HP:0000003 through two diseases; publication
55 alone supports it for the second one, so removing 55 takes a row of the
gene file and leaves Phrank's (term, gene) pairs, and therefore the model, as
they were. No other publication supports anything alone.

  P1  publication 12, gene 44  every row of the gene belongs to 12 alone
  P2  publication 12, gene 11  one of the gene's two rows belongs to 12 alone
  P3  publication 77, gene 22  no row belongs to 77 alone
  P4  excluded by the catalogue
  P5  publication 66, gene 33  accepted, but outside the temporal schedule
  P6  publication 55, gene 22  one row belongs to 55 alone; the model is unchanged

build() makes the inputs and lets the ARM ITSELF produce the temporal run the
stage will read. Needs the pinned Phrank 1.6 source (PHRANK_TEST_ARCHIVE).

As a program, it builds the world below a directory and runs the sealed
execution there, for the verification tests that run in another image:

  python3 -B fixture_world.py DIRECTORY
"""
import io
import json
import os
import shutil
import sys
from contextlib import redirect_stdout
from datetime import date
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import phrank
from common import files
from patients.novelty.classification import classify
from phrank import engine, measurement
from phrank.models import Datasets
from phrank.test_normalization import OBO

import phrank_removal

STUDY = date(2026, 10, 23)
HEADER = "database_id\tdisease_name\tqualifier\thpo_id\treference\n"
GENE_HEADER = "ncbi_gene_id\tgene_symbol\thpo_id\thpo_name\tfrequency\tdisease_id\n"
GENES = (GENE_HEADER
         + "11\tA\tHP:0000002\tfirst\t-\tOMIM:1\n"
         + "22\tB\tHP:0000003\tsecond\t-\tOMIM:2\n"
         + "33\tC\tHP:0000004\tintersection\t-\tOMIM:3\n"
         + "44\tD\tHP:0000004\tintersection\t-\tOMIM:4\n"
         + "11\tA\tHP:0000004\tintersection\t-\tOMIM:1\n"
         + "22\tB\tHP:0000003\tsecond\t-\tOMIM:5\n")
HPOA = (HEADER
        + "OMIM:1\tA\t\tHP:0000002\tPMID:99\n"
        + "OMIM:1\tA\t\tHP:0000004\tPMID:12\n"
        + "OMIM:2\tB\t\tHP:0000003\tPMID:99;PMID:12\n"
        + "OMIM:3\tC\t\tHP:0000004\tOMIM:3\n"
        + "OMIM:4\tD\t\tHP:0000004\tPMID:12\n"
        + "OMIM:5\tE\t\tHP:0000003\tPMID:55\n")


def patient(identifier, pmid, gene, terms, *, published="2024-07-05", exclusion=""):
    return {"patient_id": identifier, "assembly": "hg38", "sex": "UNKNOWN_SEX", "exclusion": exclusion,
            "diseases": [{"id": "OMIM:" + gene[0]}], "excluded_hpo_ids": [], "hpo_ids": terms, "truth": {"entrez_id": gene},
            "variants": [], "novelty": classify({"diseases": []}, {}),
            "publication": {"date": published, "lower": published, "upper": published, "pmid": pmid, "same_work_pmids": []}}


def build(root, archive=None):
    root = Path(root).resolve()
    archive = Path(archive or os.environ["PHRANK_TEST_ARCHIVE"])
    resources = Path(phrank.__file__).with_name("resources.json")
    owned = root / archive.name
    shutil.copyfile(archive, owned)
    work = root / "work"
    with patch("phrank.engine.acquisition.obtain", return_value=owned):
        handle = engine.initialize(STUDY, work / "phrank", files.read_json(resources))
    proof = root / "proof-inputs" / "hpo"
    proof.mkdir(parents=True)
    (proof / "genes_to_phenotype.txt").write_bytes(GENES.encode())
    (proof / "phenotype.hpoa").write_bytes(HPOA.encode())
    interval = {"id": "hpo_2024-07-01", "release": "v2024-07-01", "assembly": "hg38", "start_inclusive": "2024-07-01",
                "resources": {name: {"name": name, "url": "https://example.org/" + name} for name in ("hp.obo", "genes_to_phenotype.txt")}}
    obo = phrank_removal.obo_location(work, interval)
    obo.parent.mkdir(parents=True)
    obo.write_text(OBO, encoding="utf-8")
    prepared = root / "patients" / "prepared"
    prepared.mkdir(parents=True)
    rows = [patient("P1", "12", "44", ["HP:0000004"]), patient("P2", "12", "11", ["HP:0000004"]),
            patient("P3", "77", "22", ["HP:0000003"]),
            patient("P4", "88", "22", ["HP:0000003"], exclusion="unsupported_causal_allele"),
            patient("P5", "66", "33", ["HP:0000004"], published="2020-01-01"),
            patient("P6", "55", "22", ["HP:0000003"])]
    catalogue = prepared / "patients.jsonl"
    catalogue.write_text("".join(json.dumps(row, sort_keys=True) + "\n" for row in rows), encoding="utf-8", newline="\n")
    manifest = prepared / "manifest.json"
    files.write_json(manifest, {"catalogue": files.identity(catalogue), "counts": {"ready": 5, "unsupported_causal_allele": 1}})
    listing = root / "datasets.json"
    files.write_json(listing, {"intervals": [interval]})
    scratch = root / "scratch"
    scratch.mkdir()
    clean = root / "clean"
    location = {"hp.obo": obo, "genes_to_phenotype.txt": proof / "genes_to_phenotype.txt"}
    held = {"common": SimpleNamespace(patients=SimpleNamespace(manifest=manifest, patients=catalogue)), "engine": handle,
            "datasets": Datasets(root / "datasets", listing, (interval,))}
    # The temporal run: the arm's own measurement, with its independent inspection.
    with patch("phrank.dataset_processing.tempfile.gettempdir", return_value=str(scratch)), \
            patch("phrank.acquisition.obtain", side_effect=lambda resource, _: location[resource["name"]]):
        measurement.run(held, {"study_date": STUDY, "analysis": {"deep_inspection": True}}, clean / STUDY.isoformat())
    files.write_json(clean / STUDY.isoformat() / "provenance.json",
                     {"prepared_patients": {"identity": files.identity(manifest), "record": files.read_json(manifest)}})
    plan = files.read_json(Path(phrank_removal.__file__).with_name("removal-plan.json"))
    plan["release"].update(dataset_id="hpo_2024-07-01", hpo_release="v2024-07-01",
                           files={"phenotype.hpoa": files.digest(proof / "phenotype.hpoa"),
                                  "genes_to_phenotype.txt": files.digest(proof / "genes_to_phenotype.txt")})
    files.write_json(root / "plan.json", plan)
    files.write_json(root / "rerun-freeze.json", {"status": "frozen_before_native_rerun",
                                                 "identity": {"source_manifest_sha256": "0" * 64, "plan_sha256": "1" * 64}})
    return SimpleNamespace(root=root, work=work, clean=clean, plan=root / "plan.json", freeze=root / "rerun-freeze.json",
                           proof=root / "proof-inputs", resources=resources, interval=interval)


def execute(world, output="output", **options):
    arguments = SimpleNamespace(clean_run=world.clean, clean_freeze=world.freeze, proof_inputs=world.proof, work=world.work,
                                output=world.root / output, plan=world.plan, workers=2, chunk=2, rehearsal=False, publication=None)
    for name, value in options.items():
        setattr(arguments, name, value)
    plan = files.read_json(world.plan)
    clean = phrank_removal.read_clean_run(world.clean, STUDY, plan["release"]["dataset_id"])
    with redirect_stdout(io.StringIO()):
        code = phrank_removal.run(arguments, {"study_date": STUDY, "resources": world.resources}, clean, plan)
    if code != 0:
        raise ValueError("The fixture execution did not complete")
    return world.root / output


if __name__ == "__main__":
    target = Path(sys.argv[1])
    target.mkdir(parents=True, exist_ok=True)
    if any(target.iterdir()):
        raise SystemExit("The fixture directory must be empty: " + str(target))
    made = build(target)
    result = execute(made)
    # The verification of the fixture needs the fixture's plan beside the code.
    print(json.dumps({"status": "fixture_ready", "execution": str(result), "temporal": str(made.clean), "proof_inputs": str(made.proof),
                      "plan": str(made.plan), "execution_status": files.read_json(result / "execution.json")["status"]}))
