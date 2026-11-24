"""Date boundaries and provider metadata must determine reproducible source choices."""

import copy
import tempfile
import unittest
from datetime import date
from pathlib import Path

from common import files
from . import configuration, selection, sources


class SelectionTests(unittest.TestCase):
    def release(self, identity, timestamp, **asset):
        return {"id": str(identity), "available_at": timestamp, "files": [{"name": "cases.zip", **asset}]}

    def test_latest_publication_includes_entire_cutoff_date(self):
        old = self.release(1, "2026-01-01T00:00:00+00:00")
        selected = self.release(2, "2026-06-09T23:59:59+00:00")
        future = self.release(3, "2026-06-10T00:00:00+00:00")
        self.assertIs(selection.select([future, old, selected], date(2026, 6, 9), ["cases.zip"]), selected)

        with self.assertRaisesRegex(ValueError, "No published"):
            selection.select([old], date(2025, 12, 31), ["cases.zip"])

    def test_newest_release_missing_file_does_not_fall_back(self):
        old = self.release(1, "2026-01-01T00:00:00+00:00")
        incomplete = self.release(2, "2026-06-01T00:00:00+00:00")
        incomplete["files"] = []

        with self.assertRaisesRegex(ValueError, "lacks"):
            selection.select([old, incomplete], date(2026, 6, 9), ["cases.zip"])

    def test_replaced_asset_after_cutoff_is_refused(self):
        release = self.release(1, "2026-01-01T00:00:00+00:00", updated_at="2026-06-10T00:00:00+00:00")

        with self.assertRaisesRegex(ValueError, "after the study date"):
            selection.select([release], date(2026, 6, 9), ["cases.zip"])

    def test_zenodo_backdated_publication_still_requires_record_creation(self):
        row = {"id": 12, "conceptrecid": "10", "created": "2026-09-25T01:00:00Z",
               "metadata": {"publication_date": "2026-09-01"}, "files": []}
        decoded = sources._zenodo(row)

        with self.assertRaisesRegex(ValueError, "No published"):
            selection.select([decoded], date(2026, 9, 24), [])

        self.assertEqual(selection.select([decoded], date(2026, 9, 25), [])["version"], "12")

    def test_zenodo_rejects_unrelated_version_family(self):
        with self.assertRaisesRegex(ValueError, "family"):
            sources.check_catalogue([{"id": "12", "family": "10"}, {"id": "13", "family": "11"}],
                                    {"kind": "zenodo_record", "record": 12})

    def test_provider_configuration_and_portable_filenames(self):
        source = {"name": "cases", "kind": "github_release", "repository": "owner/repo", "files": ["cases.zip"]}
        self.assertEqual(configuration.read({"patients": {"sources": [source]}}), [source])

        for name in ("../cases.zip", "x\\cases.zip", "x:stream", "cases.zip.", "cases\x00.zip"):
            changed = {**source, "files": [name]}

            with self.subTest(name=name), self.assertRaises(ValueError):
                configuration.read({"patients": {"sources": [changed]}})

        with self.assertRaisesRegex(ValueError, "unique"):
            configuration.read({"patients": {"sources": [source, copy.deepcopy(source)]}})

    def test_pagination_must_remain_in_configured_repository(self):
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "releases.json"
            files.write_json(path, [])
            files.write_json(path.with_name(path.name + ".download.json"),
                             {"response_headers": '<https://api.github.com/repos/elsewhere/repo/releases>; rel="next"'})

            with self.assertRaisesRegex(ValueError, "leaves"):
                sources.read_page(path, {"kind": "github_release", "repository": "owner/repo"})
