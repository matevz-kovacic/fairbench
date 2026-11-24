"""Reviewed non-PubMed reports retain their identity and uncertain date bounds."""

import tempfile
import unittest
from pathlib import Path

from common import files
from . import dating, evidence
from .classification import classify
from .test_novelty import patient


class ExternalPublicationTests(unittest.TestCase):
    def record(self):
        return {"subject": ["gene", "HGNC:1"], "date": "2017-06", "pmid": "",
                "reviewer": "Reviewer", "reason": "Variant segregates in affected human families.",
                "external_publication": {"url": "https://example.org/congress.pdf", "title": "Human gene discovery",
                                         "type": "conference_abstract", "locator": "LBA 02, pages 4-5",
                                         "date_basis": "June 2017 congress; exact release day unknown",
                                         "sha256": "a" * 64}}

    def load(self, row):
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "discoveries.json"
            files.write_json(path, [row])

            return evidence.load({"reviewed_discoveries": files.identity(path)})

    def test_external_report_does_not_require_or_invent_a_pubmed_identifier(self):
        records = dating.resolve(self.load(self.record()), {})
        record = records[0]
        self.assertEqual(record["pmid"], "")
        self.assertEqual((record["lower"], record["upper"]), ("2017-06-01", "2017-06-30"))
        self.assertEqual(record["external_publication"], self.record()["external_publication"])
        self.assertTrue(record["usable"])
        case = patient(date="2024-04-10")
        self.assertEqual(classify(case, evidence.index([case], records))["gene_status"], "known")

    def test_overlapping_congress_month_cannot_establish_prior_knowledge(self):
        records = dating.resolve(self.load(self.record()), {})
        case = patient(date="2017-06-15")
        result = classify(case, evidence.index([case], records))
        self.assertEqual(result["gene_status"], "unresolved")
        self.assertEqual(result["resolution"]["gene"], "overlapping_publication_dates")

    def test_missing_provenance_or_invalid_source_never_becomes_reviewed_evidence(self):
        for field in ("url", "title", "type", "locator", "date_basis", "sha256"):
            row = self.record()
            del row["external_publication"][field]

            with self.subTest(field=field), self.assertRaises(ValueError):
                self.load(row)

        for field, value in (("url", "file:///tmp/abstract.pdf"), ("sha256", "not-a-checksum")):
            row = self.record()
            row["external_publication"][field] = value

            with self.subTest(field=field), self.assertRaises(ValueError):
                self.load(row)

    def test_external_source_cannot_override_a_pubmed_publication_date(self):
        row = self.record()
        row["pmid"] = "123456"

        with self.assertRaisesRegex(ValueError, "without an external date override"):
            self.load(row)

    def test_an_empty_pubmed_identifier_alone_is_not_an_external_report(self):
        row = self.record()
        del row["external_publication"]

        with self.assertRaisesRegex(ValueError, "external publication"):
            self.load(row)
