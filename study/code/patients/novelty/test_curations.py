"""Historical knowledge uses dated assertions, exact mappings and explicit conflicts."""

import csv
import tempfile
import unittest
from pathlib import Path

from . import curations
from .classification import classify
from .evidence import index
from .test_novelty import patient


class CurationTests(unittest.TestCase):
    def records(self, *changes):
        base = {"sgc_id": "SGC-1", "gene_curie": "HGNC:1", "disease_curie": "MONDO:1",
                "disease_original_curie": "OMIM:1", "submitted_as_disease_id": "OMIM:1",
                "classification_title": "Strong", "submitted_as_date": "2018-01-01 00:00:00",
                "submitted_run_date": "2019-01-01", "moi_curie": "HP:0000006"}

        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "curations.tsv"

            with path.open("w", encoding="utf-8", newline="") as stream:
                writer = csv.DictWriter(stream, fieldnames=list(base), delimiter="\t")
                writer.writeheader()
                writer.writerows({**base, **change} for change in changes or [{}])

            return list(curations.read(path, "source"))

    def classify(self, records, case=None):
        case = case or patient()

        return classify(case, index([], records))

    def test_known_pair_uses_the_publisher_mapping_without_name_matching(self):
        records = self.records()
        self.assertEqual(self.classify(records)["stratum"], "known_association")
        self.assertEqual(self.classify(records, patient(disease="MONDO:1"))["stratum"], "known_association")
        self.assertEqual(self.classify(records, patient(disease="OMIM:2"))["association_status"], "unresolved")

    def test_curation_date_does_not_backdate_a_later_submission(self):
        result = self.classify(self.records({"submitted_run_date": "2021-01-01"}))
        self.assertEqual(result["gene_status"], "unresolved")

    def test_limited_support_and_absence_never_establish_known_or_new(self):
        for classification in ("Limited", "Supportive", "No Known Disease Relationship", "Animal Model Only"):
            self.assertEqual(self.classify(self.records({"classification_title": classification}))["stratum"], "unresolved")

    def test_missing_submission_date_remains_unresolved(self):
        self.assertEqual(self.classify(self.records({"submitted_run_date": ""}))["stratum"], "unresolved")

    def test_conflicting_assertions_prevent_an_unqualified_known_label(self):
        result = self.classify(self.records({}, {"sgc_id": "SGC-2", "classification_title": "Disputed Evidence"}))
        self.assertEqual(result["association_status"], "unresolved")
        self.assertEqual(result["gene_status"], "unresolved")

    def test_dispute_of_one_association_does_not_erase_another_established_association(self):
        records = self.records({}, {"sgc_id": "SGC-2", "classification_title": "Disputed Evidence"},
                               {"sgc_id": "SGC-3", "disease_curie": "MONDO:2", "disease_original_curie": "OMIM:2",
                                "submitted_as_disease_id": "OMIM:2"})
        result = self.classify(records)
        self.assertEqual(result["association_status"], "unresolved")
        self.assertEqual(result["gene_status"], "known")
