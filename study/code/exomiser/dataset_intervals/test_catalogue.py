"""
Unit: exomiser.dataset_intervals.test_catalogue
Layer: Tests
Purpose: Exercise source boundaries and catalogue semantics through public APIs.
Contract: Use isolated source fixtures and receipts, with no external network.
          Check comments versus original posts, component coverage, pagination,
          UTC dates, malformed sources, download claims and fixed study horizons.
          Run with python -m unittest exomiser.dataset_intervals.test_catalogue.
"""

import json
import tempfile
import unittest
from datetime import date
from pathlib import Path

from . import catalogue, sources


class CatalogueTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.path = Path(self.directory.name) / "source.html"
        self.url = "https://example.org/data/"

    def parse(self, content, kind, *, url=None, headers="", **context):
        source_url = url or self.url
        self.path.write_text(content, encoding="utf-8")
        receipt = {"final_url": source_url, "response_headers": headers}
        receipt_path = self.path.with_name(self.path.name + ".download.json")
        receipt_path.write_text(json.dumps(receipt), encoding="utf-8")
        request = {"kind": kind, "url": source_url, **context}
        return sources.read_source(self.path, request)

    def test_directory_retains_component_and_checksum_links(self):
        content = '<a href="1805_hg38.zip">genome</a><a href="1805_hg38.sha256">hash</a><a href="1807_phenotype.zip">phenotype</a>'
        records = self.parse(content, "directory")["records"]
        self.assertEqual([(r["release"], r["component"]) for r in records], [("1805", "hg38"), ("1807", "phenotype")])
        self.assertEqual(records[0]["checksum_url"], self.url + "1805_hg38.sha256")
        self.assertTrue(all(not record["available_by"] for record in records))

    def test_empty_or_unrelated_directory_is_not_success(self):
        for content in ("", "<html>Sign in</html>"):
            with self.subTest(content=content), self.assertRaises(ValueError) as caught:
                self.parse(content, "directory")
            self.assertEqual(caught.exception.args[0]["code"], "source_empty_directory")

    def test_only_original_post_dates_covered_components(self):
        content = '<relative-time datetime="2025-03-07T00:00:00Z"></relative-time><td class="comment-body"><a href="2502_phenotype.zip">data</a></td><td class="comment-body"><a href="2502_hg38.zip">later comment</a></td>'
        records = self.parse(content, "announcement")["records"]
        self.assertEqual(len(records), 1)
        self.assertEqual(records[0]["component"], "phenotype")
        self.assertEqual(records[0]["available_by"], "2025-03-07")

    def test_utc_date_and_missing_timestamp(self):
        content = '<relative-time datetime="2025-03-07T23:30:00-02:00"></relative-time><td class="comment-body"><a href="2502_hg38.zip">data</a></td>'
        record = self.parse(content, "announcement")["records"][0]
        self.assertEqual(record["available_by"], "2025-03-08")
        with self.assertRaises(ValueError) as caught:
            self.parse('<td class="comment-body">data</td>', "announcement")
        self.assertEqual(caught.exception.args[0]["code"], "source_announcement_invalid")

    def test_archived_listing_uses_memento_not_url_timestamp(self):
        url = "https://web.archive.org/web/20210101000000/https://example.org/data/"
        headers = "memento-datetime: Wed, 10 Feb 2021 16:45:37 GMT\r\n"
        record = self.parse('<a href="2102_hg38.zip">data</a>', "archive", url=url, headers=headers)["records"][0]
        self.assertEqual(record["available_by"], "2021-02-10")
        self.assertEqual(record["date_basis"], "archived_listing")
        self.assertEqual(record["download_url"], "https://example.org/data/2102_hg38.zip")

    def test_public_download_claim_without_directory_path(self):
        report = {"body": "I have downloaded the 2003_hg38 and 2003_phenotype.",
                  "created_at": "2020-04-09T12:36:40Z", "html_url": self.url,
                  "comments_url": "https://api.github.com/repos/example/project/issues/1/comments",
                  "author_association": "NONE"}
        records = self.parse(json.dumps(report), "usage_report")["records"]
        self.assertEqual({record["component"] for record in records}, {"hg38", "phenotype"})

    def test_version_setting_is_not_download_evidence(self):
        report = {"body": "# exomiser.hg38.data-version=1902", "created_at": "2020-04-09T12:36:40Z",
                  "html_url": self.url, "comments_url": self.url + "comments", "author_association": "NONE"}
        self.assertEqual(self.parse(json.dumps(report), "usage_report")["records"], [])

    def test_unscoped_availability_comment_is_not_component_evidence(self):
        comment = {"body": "1902 data release is now available", "created_at": "2019-09-17T13:02:37Z",
                   "html_url": self.url, "author_association": "OWNER"}
        result = self.parse(json.dumps([comment]), "issue_comments")
        self.assertEqual(result["records"], [])
        self.assertEqual(len(result["notes"]), 1)

    def test_index_follows_pagination_and_discovers_discussions(self):
        url = "https://github.com/exomiser/Exomiser/discussions/categories/data-release"
        content = '<a href="/exomiser/Exomiser/discussions/640">data</a><a rel="next" href="?page=2">Next</a>'
        requests = self.parse(content, "announcement_index", url=url)["requests"]
        self.assertEqual(requests, [{"kind": "announcement", "url": "https://github.com/exomiser/Exomiser/discussions/640"},
                                    {"kind": "announcement_index", "url": url + "?page=2"}])

    def test_approved_release_announcement_retains_assumption_and_horizon(self):
        comment = {
            "body": "The 12.0.1 binary and 1902 data release is now available from https://example.org/latest/",
            "created_at": "2019-09-17T13:02:37Z",
            "html_url": "https://github.com/exomiser/Exomiser/issues/325#issuecomment-532210576",
            "user": {"login": "julesjacobsen"},
            "author_association": "CONTRIBUTOR",
        }
        announcement = self.parse(json.dumps([comment]), "issue_comments")["records"]
        directory = self.parse(
            '<a href="1902_hg19.zip">hg19</a><a href="1902_hg38.zip">hg38</a>'
            '<a href="1902_phenotype.zip">phenotype</a>',
            "directory",
        )["records"]

        before = catalogue.build_catalogue(directory + announcement, date(2019, 9, 16))
        on_date = catalogue.build_catalogue(directory + announcement, date(2019, 9, 17))

        self.assertEqual(len(on_date), 3)
        self.assertTrue(all(row["date_basis"] == "unresolved" for row in before))

        for row in on_date:
            self.assertEqual(row["announcement_date"], "2019-09-17")
            self.assertEqual(row["available_by"], "2019-09-17")
            self.assertEqual(row["date_basis"], "release_announcement_assumed")
            self.assertIn("study assumption", row["notes"])

    def test_approved_announcement_rejects_changed_author_or_statement(self):
        comment = {
            "body": "1902 data release is now available",
            "created_at": "2019-09-17T13:02:37Z",
            "html_url": "https://github.com/exomiser/Exomiser/issues/325#issuecomment-532210576",
            "user": {"login": "julesjacobsen"},
        }

        for changes in ({"user": {"login": "someone_else"}}, {"body": "1902 data release is not available"}):
            with self.subTest(changes=changes), self.assertRaises(ValueError) as caught:
                self.parse(json.dumps([comment | changes]), "issue_comments")

            self.assertEqual(caught.exception.args[0]["code"], "source_announcement_changed")

    def test_future_evidence_is_not_used_at_earlier_cutoff(self):
        directory = self.parse('<a href="2502_hg38.zip">data</a>', "directory")["records"]
        content = '<relative-time datetime="2025-03-07T00:00:00Z"></relative-time><td class="comment-body"><a href="2502_hg38.zip">data</a></td>'
        announcement = self.parse(content, "announcement")["records"]
        before = catalogue.build_catalogue(directory + announcement, date(2025, 3, 6))[0]
        same_day = catalogue.build_catalogue(directory + announcement, date(2025, 3, 7))[0]
        self.assertEqual(before["date_basis"], "unresolved")
        self.assertEqual(before["available_by"], "")
        self.assertEqual(same_day["announcement_date"], "2025-03-07")

    def test_equal_bounds_do_not_combine_components(self):
        content = '<a href="2102_hg38.zip">genome</a><a href="2102_phenotype.zip">phenotype</a>'
        url = "https://web.archive.org/web/20210210164537/https://example.org/data/"
        headers = "memento-datetime: Wed, 10 Feb 2021 16:45:37 GMT\r\n"
        records = self.parse(content, "archive", url=url, headers=headers)["records"]
        rows = catalogue.build_catalogue(records, date(2026, 10, 23))
        self.assertEqual(len(rows), 2)
        self.assertTrue(all(not row["announcement_date"] for row in rows))
        self.assertEqual(rows, catalogue.build_catalogue(list(reversed(records)), date(2026, 10, 23)))


if __name__ == "__main__":
    unittest.main()
