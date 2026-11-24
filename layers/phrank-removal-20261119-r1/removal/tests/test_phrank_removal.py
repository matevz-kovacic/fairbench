"""Tests of the Phrank source-removal stage.

Run inside the Phrank image of the temporal run, with this directory's parent
mounted read-only:

  python3 -B -m unittest discover -s /removal/tests -v

FilterTest restates, for unittest, the five requirements of the preserved
tests of source_removal.py and adds the empty-set cases. StageTest needs the
pinned Phrank 1.6 source (PHRANK_TEST_ARCHIVE, as the arm's own native test):
the temporal run it reads is made by the arm's own measurement on a small
hand-checked ontology, and the stage must reproduce that run's cells before
it may report anything. Every row here is synthetic.
"""
import json
import os
import sqlite3
import sys
import tempfile
import unittest
from contextlib import closing
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from common import files
from measurements import planning

import fixture_world
import phrank_removal
import source_removal
from fixture_world import GENE_HEADER, HPOA, STUDY, patient


def filter_inputs(root):
    annotations = ("# release metadata\r\n"
                   "#database_id\tdisease_name\tqualifier\thpo_id\treference\r\n"
                   "OMIM:1\tA\t\tHP:1\tPMID:12\r\n"
                   "OMIM:1\tA\t\tHP:2\tPMID:12\r\n"
                   "OMIM:1\tA\t\tHP:2\tPMID:99\r\n"
                   "OMIM:1\tA\t\tHP:3\tPMID:12;ORPHA:1\r\n"
                   "OMIM:1\tA\t\tHP:4\tPMID:12\r\n"
                   "OMIM:1\tA\tNOT\tHP:4\tPMID:99\r\n"
                   "OMIM:1\tA\t\tHP:5\tPMID:12;PMID:120\r\n"
                   "OMIM:1\tA\tNOT\tHP:7\tPMID:12\r\n")
    genes = GENE_HEADER + "".join("1\tGENE\tHP:%d\tTerm\t\tOMIM:1\n" % number for number in range(1, 8))
    first, second = root / "phenotype.hpoa", root / "genes.txt"
    first.write_bytes(annotations.encode())
    second.write_bytes(genes.encode())
    return first, second


class FilterTest(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()

    def test_removal_keeps_independent_unknown_and_unmatched_support(self):
        first, second = filter_inputs(self.root)
        report = source_removal.prepare(first, self.root / "out", ["PMID:12"], genes_source=second)
        text = (self.root / "out/genes_to_phenotype.txt").read_text()
        self.assertEqual(report["positive_assertions_removed"], [["OMIM:1", "HP:1"], ["OMIM:1", "HP:4"]])
        for term in ("HP:2", "HP:3", "HP:5", "HP:6", "HP:7"):
            self.assertIn(term + "\t", text)
        self.assertNotIn("HP:1\t", text)
        self.assertNotIn("HP:4\t", text)
        # A negated row is not independent support for a positive assertion.
        self.assertIn("\tNOT\tHP:4\tPMID:99", (self.root / "out/phenotype.hpoa").read_text())
        counts = report["genes"]["counts"]
        self.assertEqual(counts["source_exclusive_rows_removed"], 2)
        self.assertEqual(sum(counts.values()), 7)

    def test_an_assertion_with_only_negated_rows_is_never_removed(self):
        first, second = filter_inputs(self.root)
        report = source_removal.prepare(first, self.root / "out", ["PMID:12"], genes_source=second)
        # HP:7 has one row, negated, citing only the target. The row leaves the
        # annotation file, but there is no positive assertion to remove.
        self.assertNotIn(["OMIM:1", "HP:7"], report["positive_assertions_removed"])
        self.assertIn("HP:7\t", (self.root / "out/genes_to_phenotype.txt").read_text())
        self.assertGreaterEqual(report["genes"]["counts"]["unmatched_provenance_retained"], 1)

    def test_a_publication_that_supports_nothing_alone_changes_no_byte(self):
        first, second = filter_inputs(self.root)
        for label, targets in (("absent", ["PMID:55"]), ("mixed-only", ["PMID:120"]), ("none", [])):
            report = source_removal.prepare(first, self.root / label, targets, genes_source=second)
            self.assertEqual(report["positive_assertions_removed"], [])
            self.assertEqual(second.read_bytes(), (self.root / label / "genes_to_phenotype.txt").read_bytes())
            self.assertEqual(report["genes"]["counts"].get("source_exclusive_rows_removed", 0), 0)
        self.assertEqual(first.read_bytes(), (self.root / "none/phenotype.hpoa").read_bytes())

    def test_publication_identifiers_are_exact_not_substrings(self):
        targets = {"PMID:12", "DOI:10.1234/example"}
        self.assertEqual(source_removal.support("PMID:12;https://doi.org/10.1234/EXAMPLE", targets), "source_exclusive_removed")
        self.assertEqual(source_removal.support("PMID:120", targets), "other_publication_support_retained")
        self.assertEqual(source_removal.support("", targets), "unknown_support_retained")
        self.assertEqual(source_removal.support("PMID:12;unresolved", targets), "unknown_support_retained")
        self.assertEqual(source_removal.support("PMID:12;OMIM:1", targets), "unknown_support_retained")

    def test_sources_and_existing_outputs_are_never_overwritten(self):
        first, second = filter_inputs(self.root)
        before = first.read_bytes()
        with self.assertRaises(ValueError):
            source_removal.hpoa(first, first, {"PMID:12"})
        with self.assertRaises(FileExistsError):
            source_removal.hpoa(first, second, {"PMID:12"})
        self.assertEqual(first.read_bytes(), before)
        self.assertTrue(second.exists())
        source_removal.prepare(first, self.root / "out", ["PMID:12"], genes_source=second)
        with self.assertRaises(FileExistsError):
            source_removal.prepare(first, self.root / "out", ["PMID:12"], genes_source=second)

    def test_gene_file_without_disease_identity_is_rejected(self):
        source = self.root / "unsupported.txt"
        source.write_text("ncbi_gene_id\tgene_symbol\thpo_id\thpo_name\n")
        with self.assertRaises(ValueError):
            source_removal.gene_rows(source, self.root / "out", set(), set())
        self.assertFalse((self.root / "out").exists())

    def test_the_shipped_plan_names_the_shipped_filter(self):
        directory = Path(phrank_removal.__file__).resolve().parent
        plan = files.read_json(directory / "removal-plan.json")
        self.assertEqual(plan["operation"]["filter_sha256"], files.digest(directory / "source_removal.py"))
        self.assertEqual(plan["system"], "phrank")
        self.assertRegex(plan["release"]["dataset_id"], r"\Ahpo_\d{4}-\d{2}-\d{2}\Z")


class PopulationTest(unittest.TestCase):
    interval = {"id": "hpo_2024-07-01", "start_inclusive": "2024-07-01", "assembly": "hg38"}

    def test_accepted_patients_become_jobs_with_the_schedule_fields_of_the_temporal_run(self):
        rows = [patient("P1", "12", "44", ["HP:0000004"]), patient("P2", "12", "11", ["HP:0000004"]),
                patient("P3", "77", "22", ["HP:0000003"], published="2020-01-01"),
                patient("P4", "88", "22", ["HP:0000003"], exclusion="unsupported_causal_allele")]
        study, publications, patients = phrank_removal.population(rows, self.interval)
        self.assertEqual([job["patient_id"] for job in study["jobs"]], ["P1", "P2", "P3"])
        self.assertEqual(study["exclusions"], [{"patient_id": "P4", "reason": "unsupported_causal_allele"}])
        self.assertEqual(publications, {"PMID:12": ["P1", "P2"], "PMID:77": ["P3"]})
        self.assertEqual(set(patients), {"P1", "P2", "P3", "P4"})
        # The same patient, scheduled by the temporal experiment's own planner.
        temporal = planning.build(rows[:1], [{**self.interval, "id": "hpo_2024-07-01"}], STUDY)["jobs"][0]
        ours = study["jobs"][0]
        for name in phrank_removal.CONTEXT_COLUMNS:
            self.assertEqual(ours[name], temporal[name], name)
        self.assertEqual(ours["dataset_index"], 0)

    def test_a_patient_without_gene_identifier_is_an_exclusion_not_a_job(self):
        row = patient("P1", "12", "44", ["HP:0000004"])
        row["truth"] = {"entrez_id": ""}
        study, _, _ = phrank_removal.population([row, patient("P2", "12", "11", ["HP:0000004"])], self.interval)
        self.assertEqual(study["exclusions"], [{"patient_id": "P1", "reason": "phrank_truth_entrez_id_missing"}])

    def test_duplicate_patients_and_missing_publication_identifiers_stop(self):
        row = patient("P1", "12", "44", ["HP:0000004"])
        with self.assertRaisesRegex(ValueError, "Duplicate patient"):
            phrank_removal.population([row, dict(row)], self.interval)
        broken = patient("P2", "", "44", ["HP:0000004"])
        with self.assertRaisesRegex(ValueError, "PubMed identifier"):
            phrank_removal.population([broken], self.interval)


class RecordTest(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()

    def test_an_output_directory_is_frozen_for_one_identity(self):
        first = phrank_removal.freeze(self.root, {"plan_sha256": "a", "mode": "sealed"})
        self.assertEqual(first["status"], "frozen_before_removal_scoring")
        self.assertEqual(phrank_removal.freeze(self.root, {"plan_sha256": "a", "mode": "sealed"}), first)
        with self.assertRaisesRegex(ValueError, "frozen for another"):
            phrank_removal.freeze(self.root, {"plan_sha256": "b", "mode": "sealed"})

    def test_a_repeated_intervention_must_reproduce_its_record(self):
        result = {"label": "PMID:12", "intervention": {"target_references": ["PMID:12"], "genes": {"counts": {}}},
                  "normalized": {"dag": "d", "annotations": "changed"}, "annotations": {"source_rows": 3}, "inspection": {"status": "passed"}}
        record = phrank_removal.intervention_record(self.root, result, ["P2", "P1"], "untreated")
        self.assertTrue(record["model_changed"])
        self.assertEqual(record["patients"], ["P1", "P2"])
        phrank_removal.intervention_record(self.root, result, ["P1", "P2"], "untreated")
        different = {**result, "normalized": {"dag": "d", "annotations": "other"}}
        with self.assertRaisesRegex(ValueError, "differs from its first record"):
            phrank_removal.intervention_record(self.root, different, ["P1", "P2"], "untreated")
        with self.assertRaisesRegex(ValueError, "another target"):
            phrank_removal.intervention_record(self.root, {**result, "label": "PMID:13"}, ["P1"], "untreated")


@unittest.skipUnless(os.environ.get("PHRANK_TEST_ARCHIVE"), "The stage test requires the pinned author sdist")
class StageTest(unittest.TestCase):
    """The stage against a temporal run that the arm itself produces (see fixture_world)."""

    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()
        self.world = fixture_world.build(self.root)
        self.clean = self.world.clean

    def execute(self, output="output", **options):
        return fixture_world.execute(self.world, output, **options)

    def cells(self, output, condition):
        with closing(sqlite3.connect(output / condition / "results.sqlite")) as connection:
            connection.row_factory = sqlite3.Row
            return {row["patient_id"]: dict(row) for row in connection.execute("SELECT * FROM results")}

    def test_sealed_execution_on_the_fixture(self):
        output = self.execute()
        execution = files.read_json(output / "execution.json")
        self.assertEqual(execution["status"], "sealed_execution_complete")
        self.assertEqual({name: gate["status"] for name, gate in execution["gates"].items()},
                         dict.fromkeys(("implementation", "untreated_normalization", "matched_cohort_present", "matched_cohort_metadata",
                                        "untreated_equals_temporal_run", "every_patient_evaluated_twice", "filter_counts_recombine",
                                        "scores_rederived", "unchanged_model_equals_untreated"), "passed"))
        self.assertEqual(execution["matched_cohort_patients"], 4)
        self.assertEqual(execution["summary"]["publications"], 4)
        self.assertEqual(execution["summary"]["models_changed"], 1)
        self.assertEqual(execution["summary"]["publications_with_gene_rows_removed"], 2)
        self.assertEqual(execution["summary"]["gene_rows_removed"], 3)
        untreated, removed = self.cells(output, "untreated"), self.cells(output, "removed")
        self.assertEqual(set(untreated), {"P1", "P2", "P3", "P5", "P6"})
        self.assertEqual(set(removed), {"P1", "P2", "P3", "P5", "P6"})
        # Untreated: three genes tie at the top for a patient with HP:0000004.
        for name in ("P1", "P2", "P5"):
            self.assertEqual((untreated[name]["outcome"], untreated[name]["higher_score_count"], untreated[name]["tied_score_count"],
                              untreated[name]["candidate_count"]), ("ranked", 0, 3, 4))
            self.assertAlmostEqual(untreated[name]["top1_credit"], 1 / 3)
        # Removed: the causal gene of P1 has left the candidate set. That is a
        # valid evaluation with zero credit, not an execution error.
        self.assertEqual((removed["P1"]["outcome"], removed["P1"]["correct_gene_rank"], removed["P1"]["candidate_count"],
                          removed["P1"]["tied_score_count"], removed["P1"]["top1_credit"]), ("not_ranked", None, 3, 0, 0.0))
        # P2 keeps its gene, which now lacks the term. Gene 33 alone still carries
        # it and scores higher; genes 11 and 22 each keep one of the two parent
        # terms, which are equally informative, so they tie below it.
        self.assertEqual((removed["P2"]["outcome"], removed["P2"]["higher_score_count"], removed["P2"]["tied_score_count"],
                          removed["P2"]["candidate_count"], removed["P2"]["top1_credit"]), ("ranked", 1, 2, 3, 0.0))
        self.assertEqual(removed["P2"]["top3_credit"], 1.0)
        # Publications 77 and 66 support nothing alone: same cell in both conditions.
        # Publication 55 alone supports a row of gene 22, but the gene carries the
        # same term through another disease: a row leaves the gene file, the
        # (term, gene) pairs Phrank reads do not change, and neither does a cell.
        for name in ("P3", "P5", "P6"):
            for column in phrank_removal.SCIENTIFIC:
                self.assertEqual(removed[name][column], untreated[name][column])
        record = files.read_json(output / "interventions" / "PMID_12.json")
        self.assertEqual(record["filter"]["positive_assertions_removed"], [["OMIM:1", "HP:0000004"], ["OMIM:4", "HP:0000004"]])
        self.assertTrue(record["model_changed"])
        self.assertFalse(files.read_json(output / "interventions" / "PMID_77.json")["model_changed"])
        record = files.read_json(output / "interventions" / "PMID_55.json")
        self.assertEqual(record["filter"]["positive_assertions_removed"], [["OMIM:5", "HP:0000003"]])
        self.assertEqual(record["filter"]["genes"]["counts"]["source_exclusive_rows_removed"], 1)
        self.assertEqual((record["annotations"]["source_rows"], record["annotations"]["unique_pairs"]), (5, 5))
        self.assertFalse(record["model_changed"])
        for condition in phrank_removal.CONDITIONS:
            manifest = files.read_json(output / condition / "manifest.json")
            self.assertEqual((manifest["status"], manifest["failed_cells"], manifest["pending_cells"], manifest["excluded_patients"]),
                             ("complete", 0, 0, 1))
            self.assertEqual(manifest["freeze"]["provenance"]["condition"], condition)

    def test_a_second_run_in_the_same_directory_changes_nothing(self):
        output = self.execute()
        first = {condition: files.digest(output / condition / "records.csv") for condition in phrank_removal.CONDITIONS}
        frozen = files.read_json(output / "removal-freeze.json")
        self.execute()
        self.assertEqual(files.read_json(output / "removal-freeze.json"), frozen)
        self.assertEqual({condition: files.digest(output / condition / "records.csv") for condition in phrank_removal.CONDITIONS}, first)

    def test_a_bounded_run_is_never_the_sealed_execution(self):
        output = self.execute(publication=["PMID:12"])
        execution = files.read_json(output / "execution.json")
        self.assertEqual(execution["status"], "rehearsal_complete")
        self.assertIn("not the sealed execution", execution["mode"])
        self.assertEqual(set(self.cells(output, "removed")), {"P1", "P2"})
        self.assertEqual(files.read_json(output / "removal-freeze.json")["identity"]["scope"], {"publications": ["PMID:12"]})
        # The same directory cannot afterwards be used for the full execution.
        with self.assertRaisesRegex(ValueError, "frozen for another"):
            self.execute()

    def test_the_sealed_execution_needs_the_freeze_of_the_temporal_run(self):
        with self.assertRaisesRegex(ValueError, "freeze record"):
            self.execute(clean_freeze=None)
        self.execute(output="rehearsal", clean_freeze=None, rehearsal=True)

    def test_another_implementation_stops_the_sealed_execution(self):
        path = self.clean / STUDY.isoformat() / "manifest.json"
        manifest = files.read_json(path)
        name = sorted(manifest["freeze"]["provenance"]["implementation"])[0]
        manifest["freeze"]["provenance"]["implementation"][name] = "0" * 64
        files.write_json(path, manifest)
        with self.assertRaisesRegex(ValueError, "Gate failed: implementation"):
            self.execute()
        output = self.execute(output="rehearsal", rehearsal=True)
        self.assertEqual(files.read_json(output / "execution.json")["gates"]["implementation"]["status"], "differs_in_rehearsal")

    def test_a_temporal_cell_that_is_not_reproduced_stops_the_execution(self):
        database = self.clean / STUDY.isoformat() / "results.sqlite"
        with closing(sqlite3.connect(database)) as connection, connection:
            connection.execute("UPDATE results SET tied_score_count=2 WHERE patient_id='P2'")
        for options in ({}, {"output": "rehearsal", "rehearsal": True}):
            with self.assertRaisesRegex(ValueError, "Gate failed: untreated_equals_temporal_run"):
                self.execute(**options)

    def test_a_temporal_cell_of_a_patient_not_evaluated_here_stops_and_is_named(self):
        # The temporal store is made to hold a final-state cell for P4, whom the catalogue excludes.
        database = self.clean / STUDY.isoformat() / "results.sqlite"
        with closing(sqlite3.connect(database)) as connection, connection:
            connection.execute("DELETE FROM exclusions WHERE patient_id='P4'")
            for table in ("schedule", "results"):
                self.assertEqual(connection.execute("UPDATE " + table + " SET patient_id='P4' WHERE patient_id='P3'").rowcount, 1)
        with self.assertRaisesRegex(ValueError, r'Gate failed: matched_cohort_present.*"absent": \["P4"\]'):
            self.execute()
        output = self.execute(output="rehearsal", rehearsal=True)
        gate = files.read_json(output / "execution.json")["gates"]["matched_cohort_present"]
        self.assertEqual((gate["status"], gate["detail"]["absent"]), ("differs_in_rehearsal", ["P4"]))

    def test_other_annotation_files_than_the_plan_names_stop_before_scoring(self):
        (self.world.proof / "hpo" / "phenotype.hpoa").write_bytes((HPOA + "OMIM:9\tX\t\tHP:0000003\tPMID:12\n").encode())
        with self.assertRaisesRegex(ValueError, "expected SHA-256"):
            self.execute()
        self.assertFalse((self.root / "output" / "removal-freeze.json").exists())


if __name__ == "__main__":
    unittest.main()
