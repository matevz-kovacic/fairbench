"""Fresh source/profile links are derived, never read from saved classifications."""
from contextlib import closing
import importlib.util
import json
from pathlib import Path
import sqlite3
import sys
import tempfile
import unittest

HERE = Path(__file__).resolve().parents[1]
sys.path.insert(0,str(HERE))
sys.path.insert(0,str(HERE/"analysis"))
sys.path.insert(0,str(HERE/"source_proof"))
if (HERE/"overlays").is_dir():
    sys.path.insert(0,str(HERE.parents[1]/"reproduction/source-audit/fairbench-source-evidence-20261114-r1/audit"))
from test_fresh_analysis import fixture, fresh
MODULE=HERE/"proof_profiles.py" if (HERE/"proof_profiles.py").is_file() else HERE/"source_proof/proof_profiles.py"
spec=importlib.util.spec_from_file_location("proof_profiles",MODULE)
proof=importlib.util.module_from_spec(spec)
spec.loader.exec_module(proof)


class ProfileProofTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.root=Path(self.temp.name)
        inputs=self.root/"inputs/hpo"
        inputs.mkdir(parents=True)
        (inputs/"phenotype.hpoa").write_text("database_id\thpo_id\tqualifier\treference\nOMIM:1\tHP:1\t\tPMID:1\nOMIM:2\tHP:2\t\tPMID:2;UNPARSEABLE\n",encoding="utf-8")
        (inputs/"genes_to_phenotype.txt").write_text("ncbi_gene_id\tgene_symbol\thpo_id\tdisease_id\n1\tGENE\tHP:1\tOMIM:1\n1\tGENE\tHP:2\tOMIM:2\n",encoding="utf-8")
        self.pin=self.root/"pins.json"
        fresh.save_json(self.pin,dict(files={p.name:dict(sha256=fresh.sha(p)) for p in inputs.iterdir()}))
        for system in ("phrank","phen2disease"):
            folder=fixture(self.root/"native"/system/"2026-10-23",system)
            if system=="phrank":
                outputs={"annotations":dict(sha256=proof.hashlib.sha256(b"HP:1\t1\nHP:2\t1\n").hexdigest())}
            else:
                mappings={"disease-phenotypes.json":{"OMIM:1":["HP:1"],"OMIM:2":["HP:2"]},
                          "disease-genes.json":{"OMIM:1":["1"],"OMIM:2":["1"]},"gene-symbols.json":{"1":["GENE"]}}
                outputs={n:dict(sha256=proof.hashlib.sha256((json.dumps(v,indent=2,sort_keys=True)+'\n').encode()).hexdigest()) for n,v in mappings.items()}
            status=dict(provenance=dict(sources={"genes_to_phenotype.txt":dict(sha256=fresh.sha(inputs/"genes_to_phenotype.txt"))},
                annotations=dict(omitted_unresolved_rows=0,resolved_alias_rows=0,source_rows=2),outputs=outputs))
            with closing(sqlite3.connect(folder/"results.sqlite")) as db, db:
                for table in ("schedule","results"):
                    db.execute(f"UPDATE {table} SET dataset_id='hpo_2026-09-03',dataset_date='2026-09-03' WHERE dataset_index=1")
                db.execute("UPDATE datasets SET dataset_id=?,status=? WHERE dataset_id='s1'",("hpo_2026-09-03",json.dumps(status)))

    def tearDown(self):
        self.temp.cleanup()

    def run_proof(self):
        return proof.run(self.root/"native",self.root/"inputs",self.root/"out",self.pin)

    def test_fresh_sources_and_profiles_without_expected_results(self):
        result=self.run_proof()
        self.assertEqual(result["status"],"passed")
        self.assertEqual(result["resource_rows_changed"],0)
        cases=fresh.pd.read_csv(self.root/"out/cases-phrank.csv")
        self.assertEqual(list(cases.category),["some_exclusive","some_exclusive","none_exclusive","none_exclusive"])
        self.assertEqual(sum(cases.own_only_rows),2)

    def test_source_pin_mismatch(self):
        with (self.root/"inputs/hpo/phenotype.hpoa").open("a") as stream:
            stream.write("OMIM:2\tHP:2\t\tPMID:2\n")
        with self.assertRaisesRegex(ValueError,"source identity"):
            self.run_proof()

    def test_consumed_profile_mismatch(self):
        dbpath=self.root/"native/phrank/2026-10-23/results.sqlite"
        with closing(sqlite3.connect(dbpath)) as db, db:
            row=db.execute("SELECT status FROM datasets WHERE dataset_id='hpo_2026-09-03'").fetchone()
            status=json.loads(row[0]);status["provenance"]["outputs"]["annotations"]["sha256"]="a"*64
            db.execute("UPDATE datasets SET status=? WHERE dataset_id='hpo_2026-09-03'",(json.dumps(status),))
        with self.assertRaisesRegex(ValueError,"Rebuilt profile differs"):
            self.run_proof()


if __name__ == "__main__":
    unittest.main()
