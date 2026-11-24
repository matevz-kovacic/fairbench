"""Tests of the independent verification and of the result tables.

Run inside the source-proof image of the temporal run, after fixture_world.py
has built its synthetic world and execution in the Phrank image:

  REMOVAL_FIXTURE=/fixture python -B -m unittest discover -s /removal/tests -p 'test_removal_verify.py' -v

The first test verifies the untouched execution. Every other test copies the
execution, changes one thing in the copy and expects the verification to
stop: a record that passes after being changed would mean the check is
vacuous. Everything is synthetic.
"""
import csv
import io
import json
import os
import shutil
import sqlite3
import sys
import tempfile
import unittest
from contextlib import closing, redirect_stdout
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

FIXTURE = os.environ.get("REMOVAL_FIXTURE")
if FIXTURE:
    import removal_tables
    import removal_verify


@unittest.skipUnless(FIXTURE, "Needs the synthetic execution made by fixture_world.py (REMOVAL_FIXTURE)")
class VerificationTest(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()
        self.fixture = Path(FIXTURE)
        self.execution = self.root / "execution"
        shutil.copytree(self.fixture / "output", self.execution)
        self.temporal = self.root / "temporal"
        shutil.copytree(self.fixture / "clean", self.temporal)

    def verify(self, **options):
        arguments = SimpleNamespace(execution=self.execution, proof_inputs=self.fixture / "proof-inputs", temporal=self.temporal,
                                    plan=self.fixture / "plan.json", output=self.root / "verification")
        for name, value in options.items():
            setattr(arguments, name, value)
        with redirect_stdout(io.StringIO()):
            self.assertEqual(removal_verify.verify(arguments), 0)
        return json.loads((self.root / "verification" / "removal-verification.json").read_text())

    def stops(self, message, **options):
        with self.assertRaisesRegex(ValueError, message):
            self.verify(**options)
        self.assertFalse((self.root / "verification" / "removal-verification.json").exists())

    def update(self, condition, statement):
        with closing(sqlite3.connect(self.execution / condition / "results.sqlite")) as connection, connection:
            self.assertEqual(connection.execute(statement).rowcount, 1)

    def test_the_untouched_execution_verifies_and_gives_the_expected_cases(self):
        report = self.verify()
        self.assertEqual((report["status"], report["sealed"]), ("verified", True))
        self.assertEqual(report["checks"]["rows"], {"publications": 4, "publications_with_rows": 2, "gene_phenotype_rows": 6, "rows_removed_in_all": 3})
        # Six rows, five distinct (term, gene) pairs, four genes. Publication 12 takes
        # two pairs with its two rows; publication 55 takes a row and no pair.
        models = report["checks"]["models"]
        self.assertEqual((models["published_pairs"], models["published_genes"], models["rebuilt"], models["changed"],
                          models["rows_removed_but_model_unchanged"]), (5, 4, 4, 1, 1))
        self.assertEqual(report["checks"]["classes"]["all_patients"], {"all_exclusive": 1, "some_exclusive": 2, "none_exclusive": 2})
        self.assertEqual(report["checks"]["classes"]["temporal_cohort"], {"all_exclusive": 1, "some_exclusive": 2, "none_exclusive": 1})
        self.assertEqual(report["checks"]["temporal"]["compared"], 4)
        self.assertEqual(report["checks"]["unchanged"], {"patients_of_publications_with_the_published_model": 3})
        with (self.root / "verification" / "cases.csv").open(newline="") as stream:
            cases = {row["patient_id"]: row for row in csv.DictReader(stream)}
        self.assertEqual({name: row["audit_class"] for name, row in cases.items()},
                         {"P1": "all_exclusive", "P2": "some_exclusive", "P3": "none_exclusive", "P5": "none_exclusive", "P6": "some_exclusive"})
        self.assertEqual((cases["P1"]["untreated_top1"], cases["P1"]["removed_top1"], cases["P1"]["removed_outcome"]), ("1/3", "0/1", "not_ranked"))
        self.assertEqual((cases["P2"]["untreated_top1"], cases["P2"]["removed_top1"], cases["P2"]["removed_top3"]), ("1/3", "0/1", "1/1"))
        self.assertEqual((cases["P5"]["in_temporal_cohort"], cases["P5"]["historical_top1"]), ("False", ""))
        self.assertEqual(cases["P3"]["historical_top1"], cases["P3"]["untreated_top1"])
        self.assertEqual((cases["P6"]["publication_rows_removed"], cases["P6"]["publication_model_changed"], cases["P6"]["untreated_top1"],
                          cases["P6"]["removed_top1"]), ("1", "False", "1/4", "1/4"))
        self.assertEqual((cases["P2"]["publication_rows_removed"], cases["P2"]["publication_model_changed"]), ("2", "True"))

        arguments = SimpleNamespace(verification=self.root / "verification", output=self.root / "tables", draws=200)
        with redirect_stdout(io.StringIO()):
            self.assertEqual(removal_tables.tables(arguments), 0)
        record = json.loads((self.root / "tables" / "removal-tables.json").read_text())
        self.assertEqual(record["patients"], {"store_wide": 5, "temporal_cohort": 4})
        self.assertEqual(record["causal_gene_no_longer_a_candidate_after_removal"], {"store_wide": 1, "temporal_cohort": 1})
        # P1 and P2 share a three-way tie; the term of P3 and P6 is carried by all four genes.
        self.assertEqual(record["temporal_cohort_patients_with_fractional_final_top1_credit"], 4)
        with (self.root / "tables" / "paired-directions-top1.csv").open(newline="") as stream:
            paired = {row["historical_credit"]: row for row in csv.DictReader(stream)}
        # The fixture's temporal run has one state, so the historical credit equals the final one.
        self.assertEqual((paired["same"]["removal_less"], paired["same"]["removal_same"], paired["same"]["removal_more"]), ("2", "2", "0"))
        self.assertEqual(paired["less"]["total"], "0")
        with (self.root / "tables" / "removal-summary.csv").open(newline="") as stream:
            summary = {(row["scope"], row["contrast"], row["top_k"]): row for row in csv.DictReader(stream)}
        row = summary[("store_wide", "untreated_final_minus_removed", "1")]
        self.assertEqual((row["patients"], row["less_credit_under_alternative"], row["same_credit"]), ("5", "2", "3"))
        # Untreated credits 1/3, 1/3, 1/4, 1/3, 1/4; after removal 0, 0, 1/4, 1/3, 1/4.
        self.assertAlmostEqual(float(row["untreated_final_percent"]), 100 * (3 * (1 / 3) + 2 * (1 / 4)) / 5)
        self.assertAlmostEqual(float(row["removed_percent"]), 100 * (2 * (1 / 4) + 1 / 3) / 5)
        self.assertAlmostEqual(float(row["difference_pp"]), 100 * (2 / 3) / 5)

    def test_a_removed_assertion_missing_from_a_record_stops(self):
        path = self.execution / "interventions" / "PMID_12.json"
        record = json.loads(path.read_text())
        record["filter"]["positive_assertions_removed"].pop()
        record["filter"]["hpoa"]["counts"]["positive_assertions_all_support_removed"] -= 1
        path.write_text(json.dumps(record))
        self.stops("Removed rows differ from the audit")

    def test_an_assertion_the_audit_does_not_attribute_stops(self):
        path = self.execution / "interventions" / "PMID_77.json"
        record = json.loads(path.read_text())
        record["filter"]["positive_assertions_removed"].append(["OMIM:2", "HP:0000003"])
        record["filter"]["hpoa"]["counts"]["positive_assertions_all_support_removed"] += 1
        path.write_text(json.dumps(record))
        self.stops("Removed rows differ from the audit")

    def test_a_candidate_status_the_audit_contradicts_stops(self):
        self.update("removed", "UPDATE results SET outcome='ranked', correct_gene_rank=1, higher_score_count=0, tied_score_count=1, "
                               "top1_credit=1, top3_credit=1, top10_credit=1 WHERE patient_id='P1'")
        self.stops("Candidate status after removal disagrees with the audit")

    def test_a_stored_credit_that_does_not_follow_from_the_counts_stops(self):
        self.update("removed", "UPDATE results SET top1_credit=1 WHERE patient_id='P2'")
        self.stops("Stored credit differs from the rule")

    def test_an_unchanged_publication_with_a_changed_cell_stops(self):
        self.update("removed", "UPDATE results SET higher_score_count=1, correct_gene_rank=2, top1_credit=0 WHERE patient_id='P3'")
        self.stops("Cells differ although the audit finds the model unchanged")

    def test_a_changed_cell_where_a_row_left_and_the_model_did_not_stops(self):
        # Publication 55 removes a row of gene 22; the pair stays through another disease.
        self.update("removed", "UPDATE results SET higher_score_count=1, correct_gene_rank=2, top1_credit=0 WHERE patient_id='P6'")
        self.stops("Cells differ although the audit finds the model unchanged")

    def test_a_model_that_is_not_the_release_without_the_audits_rows_stops(self):
        path = self.execution / "interventions" / "PMID_12.json"
        original = path.read_text()
        record = json.loads(original)
        record["normalized"]["annotations"] = json.loads((self.execution / "interventions" / "PMID_77.json").read_text())["normalized"]["annotations"]
        path.write_text(json.dumps(record))
        self.stops("The model after removal is not the published release without the audit's rows")
        record = json.loads(original)
        record["annotations"]["unique_pairs"] += 1
        path.write_text(json.dumps(record))
        self.stops("Model counts differ from the audit's table")
        path.write_text(original)
        path = self.execution / "interventions" / "PMID_55.json"
        record = json.loads(path.read_text())
        self.assertFalse(record["model_changed"])
        record["model_changed"] = True
        path.write_text(json.dumps(record))
        self.stops("statement about a changed model disagrees with the audit")

    def test_an_untreated_cell_unlike_the_temporal_run_stops(self):
        with closing(sqlite3.connect(self.temporal / "2026-10-23" / "results.sqlite")) as connection, connection:
            connection.execute("UPDATE results SET tied_score_count=2 WHERE patient_id='P2'")
        self.stops("Untreated cell differs from the temporal run")

    def test_an_execution_error_stops(self):
        self.update("removed", "UPDATE results SET outcome='failed', correct_gene_rank=NULL, candidate_count=NULL, higher_score_count=NULL, "
                               "tied_score_count=NULL, top1_credit=NULL, top3_credit=NULL, top10_credit=NULL WHERE patient_id='P2'")
        self.stops("disagrees with the audit|Execution error present")

    def test_other_code_plan_or_annotation_files_than_the_freeze_names_stop(self):
        path = self.execution / "removal-freeze.json"
        original = path.read_text()
        frozen = json.loads(original)
        frozen["identity"]["code"]["phrank_removal.py"] = "0" * 64
        path.write_text(json.dumps(frozen))
        self.stops("do not belong together")
        path.write_text(original)
        other = self.root / "other-plan.json"
        other.write_text((self.fixture / "plan.json").read_text() + "\n")
        self.stops("not the plan of the freeze", plan=other)
        inputs = self.root / "proof-inputs"
        shutil.copytree(self.fixture / "proof-inputs", inputs)
        with (inputs / "hpo" / "phenotype.hpoa").open("a") as stream:
            stream.write("OMIM:9\tX\t\tHP:0000003\tPMID:12\n")
        self.stops("not the one of the freeze", proof_inputs=inputs)

    def test_a_sealed_execution_is_not_verified_without_the_temporal_store(self):
        self.stops("verified against the temporal run", temporal=None)

    def test_a_missing_intervention_record_stops(self):
        (self.execution / "interventions" / "PMID_66.json").unlink()
        self.stops("Intervention records and evaluated publications differ")


if __name__ == "__main__":
    unittest.main()
