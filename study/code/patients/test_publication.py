"""Publication precision and the electronic-date omission seen in the old cache."""

import tempfile
import importlib
import locale
import unittest
from datetime import date
from pathlib import Path
from unittest.mock import patch

from . import doi_dates, publication, publications


class PublicationTests(unittest.TestCase):
    def test_english_months_round_trip_independent_of_locale_tables(self):
        abbreviated = "Jan Feb Mar Apr May Jun Jul Aug Sep Oct Nov Dec".split()
        full = "January February March April May June July August September October November December".split()
        for month, (short, long) in enumerate(zip(abbreviated, full), 1):
            for name in (short, long, short.upper(), long.lower()):
                with self.subTest(month=name):
                    expected = date(2020, month, 15)
                    self.assertEqual(publication.bounds(f"2020 {name} 15"), (expected, expected))

    def test_english_months_after_import_under_non_english_locale(self):
        previous = locale.setlocale(locale.LC_TIME)
        try:
            for candidate in ("de_DE.UTF-8", "de_DE", "German_Germany.1252", "German"):
                try:
                    locale.setlocale(locale.LC_TIME, candidate)
                except locale.Error:
                    continue
                break
            else:
                self.skipTest("No German LC_TIME locale installed")
            # Reload matters: the old implementation froze locale-dependent
            # names at import, so changing locale after import hid the defect.
            importlib.reload(publication)
            self.test_english_months_round_trip_independent_of_locale_tables()
        finally:
            locale.setlocale(locale.LC_TIME, previous)
            importlib.reload(publication)

    def row(self, print_date, electronic="", **extra):
        return {"pmid": "123", "status": "ok", "pubdate": print_date, "epubdate": electronic, **extra}

    def test_electronic_publication_precedes_print(self):
        resolved = publication.resolve(self.row("2023 Apr 6", "2023 Mar 29"))
        self.assertEqual(resolved["date"], "2023-03-29")

    def test_earliest_uncertain_date_retains_correct_bounds(self):
        resolved = publication.resolve(self.row("2023 Mar", "2023 Mar 29"))
        self.assertEqual((resolved["lower"], resolved["upper"]), ("2023-03-01", "2023-03-29"))

    def test_ranges_and_seasons_are_not_truncated(self):
        self.assertEqual(publication.bounds("2020 Mar-Apr"), (date(2020, 3, 1), date(2020, 4, 30)))
        self.assertEqual(publication.bounds("2020 Jan 10-20"), (date(2020, 1, 10), date(2020, 1, 20)))
        self.assertEqual(publication.bounds("2020 Spring"), (date(2020, 3, 1), date(2020, 5, 31)))

    def test_impossible_date_is_not_silently_repaired(self):
        with self.assertRaises(ValueError):
            publication.bounds("2020 Feb 31")

    def test_indexing_is_never_used_as_publication(self):
        record = publication.resolve(self.row("2024 Apr 4", full_record_index_dates=["2023-11-12"]))
        self.assertTrue(record["requires_verification"])
        self.assertEqual(record["date"], "2024-04-04")

    def test_full_record_electronic_date_corrects_missing_esummary_field(self):
        resolved = publication.resolve(self.row("2024 Apr 4", full_record_dates=["2023-11-11"], full_record_index_dates=["2023-11-12"]))
        self.assertEqual(resolved["date"], "2023-11-11")

    def test_book_chapter_is_not_a_case_publication(self):
        with self.assertRaisesRegex(ValueError, "book_chapter"):
            publication.resolve(self.row("2020", doctype="chapter"))

    def test_xml_parser_separates_electronic_publication_from_acceptance(self):
        xml = '''<PubmedArticleSet><PubmedArticle><MedlineCitation><PMID>123</PMID><Article>
          <Journal><JournalIssue><PubDate><Year>2024</Year><Month>Apr</Month><Day>4</Day></PubDate></JournalIssue></Journal>
          <ArticleDate DateType="Electronic"><Year>2023</Year><Month>11</Month><Day>11</Day></ArticleDate>
          </Article></MedlineCitation><PubmedData><History>
          <PubMedPubDate PubStatus="accepted"><Year>2022</Year><Month>10</Month><Day>2</Day></PubMedPubDate>
          <PubMedPubDate PubStatus="pubmed"><Year>2023</Year><Month>11</Month><Day>12</Day></PubMedPubDate>
          </History></PubmedData></PubmedArticle></PubmedArticleSet>'''

        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "pubmed.xml"
            path.write_text(xml)
            record = publications.parse(path)["123"]

        self.assertEqual(record["dates"], ["2023-11-11", "2024 Apr 4"])
        self.assertEqual(record["index_dates"], ["2023-11-12"])

    def test_doi_published_online_date_resolves_the_missing_electronic_date(self):
        document = {"status": "ok", "message": {"DOI": "10.1093/brain/awad380",
                    "published-online": {"date-parts": [[2023, 11, 10]]},
                    "published-print": {"date-parts": [[2024, 4, 4]]},
                    "created": {"date-parts": [[2022, 1, 1]]}}}
        dates = doi_dates.parse(document, "10.1093/brain/awad380")
        resolved = publication.resolve(self.row("2024 Apr 4", doi_publication_dates=dates,
                                               full_record_index_dates=["2023-11-12"]))
        self.assertEqual(resolved["date"], "2023-11-10")
        self.assertFalse(resolved["requires_verification"])

    def test_doi_identity_mismatch_and_invalid_date_parts_fail(self):
        document = {"status": "ok", "message": {"DOI": "10.123/one", "published": {"date-parts": [[2020, 2, 31]]}}}

        with self.assertRaisesRegex(ValueError, "identify"):
            doi_dates.parse(document, "10.123/two")

        with self.assertRaises(ValueError):
            doi_dates.parse(document, "10.123/one")

    def test_doi_partial_dates_keep_their_precision(self):
        document = {"status": "ok", "message": {"DOI": "10.123/one", "published-online": {"date-parts": [[2020, 3]]}}}
        self.assertEqual(doi_dates.parse(document, "10.123/one"), ["2020-03"])

    def test_doi_and_explicit_republication_identity_are_preserved(self):
        record = publication.resolve(self.row("2020-01-01", doi="https://doi.org/10.123/PAPER", same_work_pmids=["100"]))
        self.assertEqual(record["doi"], "10.123/paper")
        self.assertEqual(record["same_work_pmids"], ["100"])
        xml = '''<PubmedArticleSet><PubmedArticle><MedlineCitation><PMID>123</PMID>
          <CommentsCorrectionsList>
          <CommentsCorrections RefType="RepublishedFrom"><PMID>100</PMID></CommentsCorrections>
          <CommentsCorrections RefType="ErratumIn"><PMID>200</PMID></CommentsCorrections>
          </CommentsCorrectionsList></MedlineCitation></PubmedArticle></PubmedArticleSet>'''

        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "pubmed.xml"
            path.write_text(xml)
            self.assertEqual(publications.parse(path)["123"]["same_work_pmids"], ["100"])

    def test_early_indexing_requires_verification_even_with_an_electronic_date(self):
        record = publication.resolve(self.row("2021 Mar", "2020 Dec 15", full_record_index_dates=["2020-12-05"]))
        self.assertEqual(record["date"], "2020-12-15")
        self.assertTrue(record["index_precedes_publication"])
        self.assertTrue(record["requires_verification"])

    def test_publisher_online_date_corrects_pubmed_electronic_issue_date(self):
        row = self.row("2022 Dec", "2022 Dec 8", full_record_dates=["2022 Dec", "2022-12-08"],
                       full_record_electronic_dates=["2022-12-08"], full_record_index_dates=["2022-05-27"])
        self.assertTrue(publication.resolve(row)["requires_verification"])
        row.update(doi_publication_dates=["2022-05-26", "2022-12"], doi_electronic_dates=["2022-05-26"])
        record = publication.resolve(row)
        self.assertEqual(record["date"], "2022-05-26")
        self.assertFalse(record["requires_verification"])

    def test_publisher_confirmation_keeps_online_date_even_if_indexing_is_earlier(self):
        row = self.row("2021 Mar", "2020 Dec 15", full_record_index_dates=["2020-12-05"],
                       doi_publication_dates=["2020-12-15", "2021-03"], doi_electronic_dates=["2020-12-15"])
        record = publication.resolve(row)
        self.assertEqual(record["date"], "2020-12-15")
        self.assertTrue(record["index_precedes_publication"])
        self.assertFalse(record["requires_verification"])

    def test_publisher_print_date_does_not_resolve_missing_first_online_date(self):
        row = self.row("2022 Dec", "2022 Dec 8", full_record_index_dates=["2022-05-27"],
                       doi_publication_dates=["2022-12"], doi_electronic_dates=[])
        self.assertTrue(publication.resolve(row)["requires_verification"])

    def test_acquisition_checks_publisher_when_pubmed_electronic_date_is_late(self):
        xml = '''<PubmedArticleSet><PubmedArticle><MedlineCitation><PMID>35618278</PMID><Article>
          <Journal><JournalIssue><PubDate><Year>2022</Year><Month>Dec</Month></PubDate></JournalIssue></Journal>
          <ArticleDate DateType="Electronic"><Year>2022</Year><Month>12</Month><Day>8</Day></ArticleDate>
          </Article></MedlineCitation><PubmedData><ArticleIdList>
          <ArticleId IdType="doi">10.1183/13993003.00656-2022</ArticleId></ArticleIdList><History>
          <PubMedPubDate PubStatus="pubmed"><Year>2022</Year><Month>5</Month><Day>27</Day></PubMedPubDate>
          </History></PubmedData></PubmedArticle></PubmedArticleSet>'''
        document = '{"status":"ok","message":{"DOI":"10.1183/13993003.00656-2022",' \
                   '"published-online":{"date-parts":[[2022,5,26]]},"published-print":{"date-parts":[[2022,12]]}}}'
        fetched = []

        def fetch(url, destination):
            fetched.append(url)
            destination.parent.mkdir(parents=True, exist_ok=True)

            if not destination.exists():
                destination.write_text(document if "api.crossref.org" in url else xml, encoding="utf-8")

            return destination

        with tempfile.TemporaryDirectory() as temporary, patch.object(doi_dates.time, "sleep"):
            directory = Path(temporary)
            cache = directory / "dates.tsv"
            cache.write_text("pmid\tstatus\tpubdate\tepubdate\n35618278\tok\t2022 Dec\t2022 Dec 8\n", encoding="utf-8")
            first, first_evidence = publications.acquire({"35618278"}, cache, directory / "evidence", fetch)
            second, second_evidence = publications.acquire({"35618278"}, cache, directory / "evidence", fetch)

        self.assertEqual(publication.resolve(first["35618278"])["date"], "2022-05-26")
        self.assertEqual(first, second)
        self.assertEqual(first_evidence, second_evidence)
        self.assertEqual(sum("api.crossref.org" in url for url in fetched), 2)
