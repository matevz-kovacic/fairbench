"""Boundary, ranking and restart behavior of the shared measurement contract."""

import tempfile
import unittest
import csv
import sqlite3
from contextlib import closing
from dataclasses import replace
from datetime import date
from pathlib import Path

from common import files
from patients.novelty.classification import classify
from patients.novelty import annotate
from patients.novelty.test_novelty import patient as cohort_patient
from . import Measurement, planning, ranking, storage


def patient(identifier="p", lower="2020-02-01", upper=None):
    return {"patient_id": identifier, "assembly": "hg38", "exclusion": "",
            "diseases": [], "novelty": classify({"diseases": []}, {}),
            "publication": {"date": lower, "lower": lower, "upper": upper or lower}}


def intervals():
    return [{"id": identifier, "assembly": "hg38", "start_inclusive": start}
            for identifier, start in (("a", "2020-01-01"), ("b", "2020-02-01"), ("c", "2020-03-01"))]


class PlanningTests(unittest.TestCase):
    def plan(self, case):
        return planning.build([case], intervals(), date(2020, 3, 31))

    def test_same_day_snapshot_is_later_than_the_baseline(self):
        jobs = self.plan(patient())["jobs"]
        self.assertEqual([(job["dataset_id"], job["dataset_index"]) for job in jobs], [("a", 0), ("b", 1), ("c", 2)])

    def test_index_is_relative_to_each_patient(self):
        jobs = self.plan(patient(lower="2020-02-02"))["jobs"]
        self.assertEqual([(job["dataset_id"], job["dataset_index"]) for job in jobs], [("b", 0), ("c", 1)])

    def test_no_prior_snapshot_is_explicitly_excluded(self):
        plan = self.plan(patient(lower="2020-01-01"))
        self.assertFalse(plan["jobs"])
        self.assertEqual(plan["exclusions"][0]["reason"], "no_prepublication_snapshot")

    def test_unknown_assembly_is_not_silently_counted_as_missing_history(self):
        case = patient()
        case["assembly"] = "hg83"

        with self.assertRaisesRegex(ValueError, "assembly is absent"):
            self.plan(case)

    def test_partial_date_crossing_boundary_is_excluded(self):
        plan = self.plan(patient(lower="2020-01-15", upper="2020-02-15"))
        self.assertEqual(plan["exclusions"][0]["reason"], "publication_date_spans_dataset_boundary")

    def test_partial_date_inside_one_interval_is_usable(self):
        self.assertEqual(self.plan(patient(lower="2020-02-03", upper="2020-02-29"))["jobs"][0]["dataset_id"], "b")

    def test_patient_after_final_snapshot_still_has_a_baseline(self):
        self.assertEqual(len(self.plan(patient(lower="2020-03-20"))["jobs"]), 1)

    def test_publication_beyond_study_date_is_excluded(self):
        self.assertFalse(self.plan(patient(lower="2020-04-01"))["jobs"])

    def test_unresolved_publication_keeps_its_evidence_but_is_not_scheduled(self):
        case = patient()
        case["publication"]["requires_verification"] = True
        plan = self.plan(case)

        self.assertFalse(plan["jobs"])
        self.assertEqual(plan["exclusions"][0]["reason"], "publication_date_requires_verification")

    def test_missing_publication_date_is_not_scheduled(self):
        case = patient()
        case["publication"] = None
        plan = self.plan(case)

        self.assertFalse(plan["jobs"])
        self.assertEqual(plan["exclusions"][0]["reason"], "publication_date_missing")

    def test_malformed_inverted_and_out_of_bounds_dates_are_excluded(self):
        for value, reason in (({"date": "2020-2-01"}, "publication_date_invalid"),
                              ({"lower": "2020-02-30"}, "publication_date_invalid"),
                              ({"lower": "2020-03-01"}, "publication_date_interval_inverted"),
                              ({"date": "2020-03-01"}, "publication_date_outside_bounds")):
            case = patient()
            case["publication"].update(value)
            plan = self.plan(case)
            self.assertFalse(plan["jobs"])
            self.assertEqual(plan["exclusions"][0]["reason"], reason)

    def test_invalid_dataset_date_cannot_define_a_baseline(self):
        states = intervals()
        states[0]["start_inclusive"] = "2020-1-01"

        with self.assertRaisesRegex(ValueError, "canonical ISO"):
            planning.build([patient()], states, date(2020, 3, 31))

    def test_partial_publication_labels_preserve_their_full_bounds(self):
        case = patient(lower="2020-02-01", upper="2020-02-29")
        case["publication"]["date"] = "2020-02"
        self.assertEqual(self.plan(case)["exclusions"][0]["reason"], "publication_date_spans_dataset_boundary")
        case = patient(lower="2020-02-03", upper="2020-02-29")
        case["publication"]["date"] = "2020-02-03/2020-02-29"
        self.assertEqual(self.plan(case)["jobs"][0]["dataset_id"], "b")


class RankingTests(unittest.TestCase):
    def candidate(self, identifier, score):
        return {"id": identifier, "identifiers": {"entrez_id": identifier}, "score": score}

    def test_tied_scores_share_competition_rank(self):
        candidates = [self.candidate("a", .9), self.candidate("b", .7), self.candidate("c", .7)]
        self.assertEqual(ranking.rank(candidates, {"entrez_id": "c"}), (2, 3))

    def test_missing_gene_and_empty_output_have_known_counts(self):
        self.assertEqual(ranking.rank([self.candidate("a", 0)], {"entrez_id": "missing"}), (None, 1))
        self.assertEqual(ranking.rank([], {"entrez_id": "missing"}), (None, 0))

    def test_duplicate_identity_fails_and_hgnc_takes_precedence_over_entrez(self):
        with self.assertRaises(ValueError):
            ranking.rank([self.candidate("a", 1), self.candidate("a", .5)], {"entrez_id": "a"})

        value = self.candidate("a", 1)
        value["identifiers"]["hgnc_id"] = "HGNC:1"

        self.assertEqual(ranking.rank([value], {"entrez_id": "a", "hgnc_id": "HGNC:2"}), (None, 1))

    def test_shared_entrez_cannot_match_a_different_ensembl_gene(self):
        first = {"id": "ENSG1", "identifiers": {"ensembl_id": "ENSG1", "entrez_id": "1"}, "score": .9}
        second = {"id": "ENSG2", "identifiers": {"ensembl_id": "ENSG2", "entrez_id": "1"}, "score": .7}
        self.assertEqual(ranking.rank([first, second], {"ensembl_id": "ENSG2", "entrez_id": "1"}), (2, 2))


class StorageTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.directory = Path(temporary.name)
        self.plan = planning.build([patient()], intervals(), date(2020, 3, 31))

    def test_single_snapshot_selection_keeps_the_original_index(self):
        handle = storage.initialize(self.directory, self.plan, {}, snapshot_ids=["c"])
        self.assertEqual(storage.pending(handle, "c")[0]["dataset_index"], 2)
        self.assertFalse(storage.pending(handle, "a"))

    def test_failure_retries_success_is_immutable_and_resume_skips_it(self):
        handle = storage.initialize(self.directory, self.plan, {}, snapshot_ids=["c"])
        job = storage.pending(handle, "c")[0]
        storage.save(handle, Measurement(**job, correct_gene_rank=None, candidate_count=None, outcome="failed"), {"error": "test"})
        self.assertEqual(len(storage.pending(handle, "c")), 1)
        success = Measurement(**job, correct_gene_rank=2, candidate_count=3, outcome="ranked",
                              higher_score_count=1, tied_score_count=1)
        storage.save(handle, success, {})
        storage.initialize(self.directory, self.plan, {}, snapshot_ids=["c"])
        self.assertFalse(storage.pending(handle, "c"))

        with self.assertRaises(ValueError):
            storage.save(handle, success, {})

        storage.finish(handle)
        self.assertEqual(files.read_json(handle.manifest)["status"], "complete")
        self.assertEqual(len(handle.records.read_text().splitlines()), 2)

    def test_changed_scope_or_provenance_cannot_mix_results(self):
        storage.initialize(self.directory, self.plan, {"engine": "one"})

        with self.assertRaises(ValueError):
            storage.initialize(self.directory, self.plan, {"engine": "two"})

    def test_exclusion_and_measurement_are_mutually_exclusive(self):
        handle = storage.initialize(self.directory, self.plan, {}, snapshot_ids=["a"])
        record = Measurement(**self.plan["jobs"][0], correct_gene_rank=None, candidate_count=0,
                             outcome="not_ranked", higher_score_count=None, tied_score_count=0)
        storage.save(handle, record, {})

        with self.assertRaisesRegex(ValueError, "recorded results"):
            storage.exclude(handle, record.patient_id, "unsupported")

        with closing(sqlite3.connect(handle.database)) as connection, connection:
            connection.execute("DELETE FROM results")

        storage.exclude(handle, record.patient_id, "unsupported")

        with self.assertRaisesRegex(ValueError, "excluded patient"):
            storage.save(handle, record, {})

    def test_direct_database_conflict_blocks_exports_and_finalization(self):
        handle = storage.initialize(self.directory, self.plan, {}, snapshot_ids=["a"])
        record = Measurement(**self.plan["jobs"][0], correct_gene_rank=None, candidate_count=0,
                             outcome="not_ranked", higher_score_count=None, tied_score_count=0)
        storage.save(handle, record, {})
        storage.finish(handle)

        with closing(sqlite3.connect(handle.database)) as connection, connection:
            connection.execute("INSERT INTO exclusions VALUES (?, ?)", (record.patient_id, "conflict"))

        for action in (storage.finish, storage.verify_complete):
            with self.assertRaisesRegex(ValueError, "Excluded patients have"):
                action(handle)

    def test_schema_is_pinned_before_finalization(self):
        handle = storage.initialize(self.directory, self.plan, {}, snapshot_ids=["a"])
        storage.save(handle, Measurement(**self.plan["jobs"][0], correct_gene_rank=None, candidate_count=0,
                                        outcome="not_ranked", higher_score_count=None, tied_score_count=0), {})
        storage.finish(handle)
        handle.schema.write_text("{}")

        with self.assertRaisesRegex(ValueError, "schema changed"):
            storage.verify_complete(handle)

    def test_failed_run_cannot_supply_a_rank(self):
        with self.assertRaises(ValueError):
            Measurement(**self.plan["jobs"][0], correct_gene_rank=1, candidate_count=None, outcome="failed")

    def test_novelty_is_frozen_across_snapshots_and_exported_with_evidence(self):
        handle = storage.initialize(self.directory, self.plan, {})

        for job in self.plan["jobs"]:
            storage.save(handle, Measurement(**job, correct_gene_rank=1, candidate_count=3, outcome="ranked",
                                             higher_score_count=0, tied_score_count=1), {})

        storage.finish(handle)
        storage.verify_complete(handle)

        with handle.records.open(newline="") as stream:
            rows = list(csv.DictReader(stream))

        self.assertEqual({row["novelty_stratum"] for row in rows}, {"unresolved"})
        self.assertEqual(len({row["novelty_evidence_id"] for row in rows}), 1)
        metadata = files.read_json(handle.directory / "patient_metadata.json")
        self.assertEqual(metadata[0]["novelty"]["evidence_id"], rows[0]["novelty_evidence_id"])

    def test_changed_patient_label_cannot_be_saved_into_a_frozen_schedule(self):
        handle = storage.initialize(self.directory, self.plan, {})
        record = Measurement(**self.plan["jobs"][0], correct_gene_rank=1, candidate_count=2, outcome="ranked",
                             higher_score_count=0, tied_score_count=1)

        with self.assertRaisesRegex(ValueError, "frozen schedule"):
            storage.save(handle, replace(record, novelty_stratum="known_association", novelty_basis="curated_evidence"), {})

    def test_proxy_basis_survives_planning_database_and_csv_export(self):
        case = {**patient(), **cohort_patient()}
        prior = cohort_patient("prior", "10", "2010-01-01", disease="OMIM:2")
        annotate([case, prior], [])
        plan = planning.build([case], intervals(), date(2020, 3, 31))
        handle = storage.initialize(self.directory, plan, {})

        for job in plan["jobs"]:
            self.assertEqual(storage.pending(handle, job["dataset_id"])[0]["novelty_basis"], "cohort_first_observed")
            storage.save(handle, Measurement(**job, correct_gene_rank=1, candidate_count=2, outcome="ranked",
                                             higher_score_count=0, tied_score_count=1), {})

        storage.finish(handle)
        storage.verify_complete(handle)

        with handle.records.open(newline="") as stream:
            rows = list(csv.DictReader(stream))

        self.assertEqual({row["novelty_stratum"] for row in rows}, {"new_association_known_gene"})
        self.assertEqual({row["novelty_basis"] for row in rows}, {"cohort_first_observed"})

        with self.assertRaisesRegex(ValueError, "frozen schedule"):
            storage.save(handle, replace(Measurement(**plan["jobs"][0], correct_gene_rank=1, candidate_count=2, outcome="ranked",
                                                     higher_score_count=0, tied_score_count=1), novelty_basis="curated_evidence"), {})

    def test_invalid_or_inconsistent_basis_is_rejected(self):
        for basis in ("unknown", "curated_evidence"):
            with self.assertRaisesRegex(ValueError, "basis"):
                Measurement(**{**self.plan["jobs"][0], "novelty_basis": basis},
                            correct_gene_rank=1, candidate_count=2, outcome="ranked", higher_score_count=0, tied_score_count=1)

    def test_changed_evidence_cannot_be_resumed_or_finalized(self):
        handle = storage.initialize(self.directory, self.plan, {}, snapshot_ids=["a"])
        storage.save(handle, Measurement(**self.plan["jobs"][0], correct_gene_rank=1, candidate_count=2, outcome="ranked",
                                         higher_score_count=0, tied_score_count=1), {})
        storage.finish(handle)
        (handle.directory / "patient_metadata.json").write_text("[]", encoding="utf-8")

        with self.assertRaisesRegex(ValueError, "metadata changed"):
            storage.verify_complete(handle)

        with self.assertRaisesRegex(ValueError, "metadata changed"):
            storage.initialize(self.directory, self.plan, {}, snapshot_ids=["a"])
