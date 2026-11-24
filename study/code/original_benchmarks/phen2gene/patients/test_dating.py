"""Verify the complete shared dating workflow at the independent cohort boundary."""

import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from patients import doi_dates
from patients.references import publications as summaries

from . import dating


class DatingTest(unittest.TestCase):
    def test_esummary_full_xml_and_publisher_correction_are_all_used(self):
        summary = {"result": {"uids": ["123"], "123": {"uid": "123", "pubdate": "2024 Apr 4", "epubdate": "2024 Apr 1",
                    "articleids": [{"idtype": "doi", "value": "10.123/one"}]}}}
        xml = '''<PubmedArticleSet><PubmedArticle><MedlineCitation><PMID>123</PMID><Article>
          <Journal><JournalIssue><PubDate><Year>2024</Year><Month>Apr</Month><Day>4</Day></PubDate></JournalIssue></Journal>
          <ArticleDate DateType="Electronic"><Year>2024</Year><Month>4</Month><Day>1</Day></ArticleDate>
          </Article></MedlineCitation><PubmedData><History>
          <PubMedPubDate PubStatus="pubmed"><Year>2023</Year><Month>11</Month><Day>12</Day></PubMedPubDate>
          </History></PubmedData></PubmedArticle></PubmedArticleSet>'''
        publisher = {"status": "ok", "message": {"DOI": "10.123/one", "published-online": {"date-parts": [[2023, 11, 10]]},
                     "published-print": {"date-parts": [[2024, 4, 4]]}, "created": {"date-parts": [[2000, 1, 1]]}}}
        calls = []

        def fetch(url, destination):
            calls.append(url)
            destination.parent.mkdir(parents=True, exist_ok=True)
            content = xml if "efetch" in url else json.dumps(publisher if "crossref" in url else summary)
            destination.write_text(content, encoding="utf-8")

            return destination

        with tempfile.TemporaryDirectory() as temporary, patch.object(doi_dates.time, "sleep"), patch.object(summaries.time, "sleep"):
            records, evidence = dating.acquire(["123"], Path(temporary), fetch)

        self.assertEqual(records["123"]["lower"], "2023-11-10")
        self.assertFalse(records["123"]["requires_verification"])
        self.assertEqual(len(evidence), 3)
        self.assertTrue(any("esummary" in url for url in calls))
        self.assertTrue(any("efetch" in url for url in calls))
        self.assertTrue(any("crossref" in url for url in calls))


if __name__ == "__main__":
    unittest.main()
