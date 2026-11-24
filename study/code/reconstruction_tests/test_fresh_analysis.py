"""Adversarial fresh-result tests; no scientific result archive is required."""
import hashlib
import ast
from contextlib import closing
import importlib.util
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest

import numpy as np

SOURCE = Path(__file__).resolve().parents[1]
MODULE = SOURCE / "fresh_analysis.py"
if not MODULE.is_file():
    MODULE = SOURCE / "analysis/fresh_analysis.py"
spec = importlib.util.spec_from_file_location("fresh_analysis", MODULE)
fresh = importlib.util.module_from_spec(spec)
spec.loader.exec_module(fresh)


def fixture(directory, system="phrank"):
    directory.mkdir(parents=True)
    metadata = []
    with closing(sqlite3.connect(directory / "results.sqlite")) as db, db:
        db.executescript("""
            CREATE TABLE schedule (patient_id TEXT,dataset_id TEXT,dataset_index INTEGER,dataset_date TEXT,
                patient_publication_date TEXT,disease_ids TEXT,novelty_stratum TEXT,novelty_basis TEXT,novelty_evidence_id TEXT);
            CREATE TABLE results (patient_id TEXT,dataset_id TEXT,dataset_index INTEGER,dataset_date TEXT,
                patient_publication_date TEXT,disease_ids TEXT,novelty_stratum TEXT,novelty_basis TEXT,novelty_evidence_id TEXT,
                candidate_count INTEGER,correct_gene_rank INTEGER,outcome TEXT,higher_score_count INTEGER,
                tied_score_count INTEGER,top1_credit REAL,top3_credit REAL,top10_credit REAL,diagnostics TEXT);
            CREATE TABLE exclusions(patient_id TEXT,reason TEXT);
            CREATE TABLE datasets(dataset_id TEXT,status TEXT);
        """)
        for i in range(4):
            pid = f"p{i}"
            metadata.append(dict(patient_id=pid, publication=dict(pmid=str(i//2+1),
                date="2011-01-01", lower="2011-01-01", upper="2011-01-01")))
            for index, day in enumerate(("2010-01-01", "2012-01-01")):
                planned = (pid, f"s{index}", index, day, "2011-01-01", "OMIM:1", "unresolved", "unresolved", "a"*64)
                db.execute("INSERT INTO schedule VALUES (?,?,?,?,?,?,?,?,?)", planned)
                # Cases 0/2: absent -> tied first. Cases 1/3: tied first -> sole first.
                absent = i % 2 == 0 and index == 0
                tie = 0 if absent else 1 if i % 2 == 1 and index == 1 else 2
                credit = 0 if absent else 1/tie
                diagnostics = dict(expected_gene=dict(hgnc_id="HGNC:1", symbol="GENE", entrez_id="1"),
                                   unavailable_hpo_ids=[], mapped_hpo_ids={},input_sha256=str(i)*64,
                                   source_hpo_ids=['HP:0000001'])
                signed=dict(source_observed_hpo_ids=['HP:0000001'],source_excluded_hpo_ids=['HP:0000002'],
                            negative_terms_supported=system=='lirical')
                native_input=dict(observedPhenotypicFeatures=['HP:0000001'],excludedPhenotypicFeatures=['HP:0000002'])
                if system=='lirical':
                    signed['native_expected']=dict(has_errors=False,native_analysis_data=native_input)
                    diagnostics['native_inputs']=native_input
                diagnostics['phenotype_input']=signed
                db.execute("INSERT INTO results VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                    planned + (4, None if absent else 1, "not_ranked" if absent else "ranked", None if absent else 0,
                               tie, credit, 0 if absent else 1, 0 if absent else 1, json.dumps(diagnostics)))
        for i in range(2):
            db.execute("INSERT INTO datasets VALUES (?,?)", (f"s{i}", '{"status":"passed"}'))
    freeze = dict(scope=dict(patients=None, snapshots=None), planned_cells=8,
                  provenance=dict(system=system, implementation={"source.py": "a"*64}))
    fresh.save_json(directory/"manifest.json", dict(status="complete", failed_cells=0,
        pending_cells=0, recorded_cells=8, freeze=freeze))
    fresh.save_json(directory/"run.json", dict(complete=True, request=dict(implementation={"source.py": "a"*64})))
    fresh.save_json(directory/"patient_metadata.json", metadata)
    return directory


class FreshResultTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.folder = fixture(self.root/"native/phrank/2026-10-23")

    def tearDown(self):
        self.temp.cleanup()

    def read(self):
        return fresh.read_native(self.folder, "phrank")

    def sql(self, command):
        with closing(sqlite3.connect(self.folder/"results.sqlite")) as db, db:
            db.execute(command)

    def test_fractional_pairs_and_complete_synthetic_chain(self):
        before = {p.name: fresh.sha(p) for p in self.folder.iterdir()}
        pair, frame, *_ = self.read()
        estimate = fresh.summarize(pair, "phrank", "system_eligible", draws=100)
        self.assertEqual((estimate[0]["baseline_percent"], estimate[0]["later_percent"], estimate[0]["difference_pp"]), (25.,75.,50.))
        partition = fresh.supporting(pair, frame, "phrank", draws=100)["presence-contributions"]
        self.assertEqual(sum(r["contribution_pp"] for r in partition if r["top_k"] == 1), 50.)
        for system in ("exomiser", "lirical", "phen2disease"):
            fixture(self.root/"native"/system/"2026-10-23", system)
        report = fresh.run(self.root/"native", self.root/"derived", draws=100)
        self.assertEqual(report["status"], "passed")
        self.assertFalse(report["full_manuscript_reproduced"])
        self.assertEqual(before, {p.name: fresh.sha(p) for p in self.folder.iterdir()})
        saved = (self.root/"derived/main-summary.csv").read_bytes()
        fresh.run(self.root/"native", self.root/"derived", draws=100)
        self.assertEqual(saved, (self.root/"derived/main-summary.csv").read_bytes())
        self.assertTrue(fresh.verify(self.root/"native", self.root/"derived")["all_recalculated"])
        with (self.root/"derived/main-summary.csv").open("ab") as stream:
            stream.write(b"tampered\n")
        with self.assertRaisesRegex(ValueError,"Changed analysis output"):
            fresh.verify(self.root/"native", self.root/"derived")

    def test_failed_result_is_not_zero(self):
        self.sql("UPDATE results SET outcome='failed',top1_credit=0 WHERE patient_id='p0' AND dataset_index=0")
        with self.assertRaisesRegex(ValueError, "Failed outcome"):
            self.read()

    def test_missing_cell_is_not_an_absent_gene(self):
        self.sql("DELETE FROM results WHERE patient_id='p0' AND dataset_index=0")
        with self.assertRaisesRegex(ValueError, "row count"):
            self.read()

    def test_schedule_disagreement(self):
        self.sql("UPDATE results SET disease_ids='OMIM:2' WHERE patient_id='p0'")
        with self.assertRaisesRegex(ValueError, "frozen schedule"):
            self.read()

    def test_tampered_credit(self):
        self.sql("UPDATE results SET top1_credit=0.6 WHERE patient_id='p1' AND dataset_index=0")
        with self.assertRaisesRegex(ValueError, "credit mismatch"):
            self.read()

    def test_tie_cannot_exceed_candidate_count(self):
        self.sql("UPDATE results SET tied_score_count=10 WHERE patient_id='p1' AND dataset_index=0")
        with self.assertRaisesRegex(ValueError, "rank/tie"):
            self.read()

    def test_same_day_baseline_is_forbidden(self):
        rows = fresh.read_json(self.folder/"patient_metadata.json")
        rows[0]["publication"]["lower"] = "2010-01-01"
        fresh.save_json(self.folder/"patient_metadata.json", rows)
        with self.assertRaisesRegex(ValueError, "temporal endpoints"):
            self.read()

    def test_pilot_is_not_main_cohort(self):
        manifest = fresh.read_json(self.folder/"manifest.json")
        manifest["freeze"]["scope"]["patients"] = ["p0"]
        fresh.save_json(self.folder/"manifest.json", manifest)
        with self.assertRaisesRegex(ValueError, "pilot/subset"):
            self.read()

    def test_implementation_change_is_rejected(self):
        run = fresh.read_json(self.folder/"run.json")
        run["request"]["implementation"] = {"source.py": "b"*64}
        fresh.save_json(self.folder/"run.json", run)
        with self.assertRaisesRegex(ValueError, "implementation identities"):
            self.read()

    def test_unknown_term_handling_not_zero_missing(self):
        self.sql("UPDATE results SET diagnostics='{}'")
        # Keep the native truth metadata but deliberately omit term diagnostics.
        with closing(sqlite3.connect(self.folder/"results.sqlite")) as db, db:
            db.execute("UPDATE results SET diagnostics=?", (json.dumps(dict(expected_gene=dict(hgnc_id="HGNC:1",symbol="GENE",entrez_id="1"))),))
        pair, records, *_ = self.read()
        report = fresh.supporting(pair, records, "phrank", draws=100)
        self.assertFalse(report["phenotype-compatibility"].no_missing_terms_both.any())

    def test_bootstrap_recomputes_patient_denominators(self):
        values, groups, label = np.array([0.,1.,1.]), ["A","B","B"], "independent-check"
        low, high, n = fresh.interval(values, groups, label, draws=300)
        seed = fresh.SEED + int.from_bytes(hashlib.sha256(label.encode()).digest()[:8], "big")
        draw = np.random.Generator(np.random.PCG64(seed)).integers(2, size=(300,2))
        independent = [100*sum([0,2][i] for i in row)/sum([1,2][i] for i in row) for row in draw]
        self.assertEqual(n,2)
        np.testing.assert_array_equal([low[0],high[0]], np.quantile(independent,[.025,.975]))

    def test_bootstrap_matches_original_statistical_implementation(self):
        original = SOURCE.parents[1]/"paper/results-work/analyze.py"
        if not original.is_file():
            original = SOURCE/"analysis/paper/analyze.py"
        parsed = ast.parse(original.read_text(encoding="utf-8"))
        function = next(n for n in parsed.body if isinstance(n,ast.FunctionDef) and n.name == "interval")
        namespace = dict(np=np,pd=fresh.pd,hashlib=hashlib,SEED=20261109,DRAWS=10000)
        # Execute only the statistical function, never the legacy module's
        # import-time access to its archived author results.
        exec(compile(ast.Module(body=[function],type_ignores=[]),str(original),"exec"),namespace)
        values=np.array([[0.,1.],[.5,-1.],[1.,.25],[-.5,.1]])
        old=namespace["interval"](values,["B","A","A","C"],"fixed-seed-parity")
        new=fresh.interval(values,["B","A","A","C"],"fixed-seed-parity")
        self.assertEqual(old[2],new[2])
        np.testing.assert_array_equal(old[0],new[0])
        np.testing.assert_array_equal(old[1],new[1])


if __name__ == "__main__":
    unittest.main()
