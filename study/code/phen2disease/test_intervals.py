"""Reject unavailable disease associations and preserve actual release timing."""

import unittest
from datetime import date

from phen2disease.dataset_intervals.catalogue import build


def release(tag="v2024-07-01", published="2024-07-01", updated="2024-07-01"):
    return {"tag_name": tag, "published_at": published + "T00:00:00Z", "draft": False, "prerelease": False,
            "html_url": "https://example.org/" + tag, "assets": [
                {"name": name, "created_at": published, "updated_at": updated, "size": 100,
                 "browser_download_url": "https://example.org/" + tag + "/" + name, "digest": "sha256:" + "a" * 64}
                for name in ("hp.obo", "genes_to_phenotype.txt")]}


class IntervalsTest(unittest.TestCase):
    def test_replaced_asset_moves_availability(self):
        rows, omitted = build([release(updated="2024-07-08")], date(2024, 8, 1), {})
        self.assertEqual(rows[0]["start_inclusive"], "2024-07-08")
        self.assertEqual(rows[0]["resources"]["hp.obo"]["sha256"], "a" * 64)
        self.assertEqual(omitted, [])

    def test_disease_free_release_is_an_explicit_omission(self):
        unsupported = {"v2023-04-05": "disease_identifiers_missing"}
        rows, omitted = build([release(tag="v2023-04-05"), release()], date(2024, 8, 1), unsupported)
        self.assertEqual([row["id"] for row in rows], ["hpo_2024-07-01"])
        self.assertEqual(omitted, [{"release": "v2023-04-05", "reason": "disease_identifiers_missing"}])

    def test_missing_or_future_assets_are_explicit_omissions(self):
        missing = release()
        missing["assets"].pop()
        rows, omitted = build([missing, release(updated="2024-09-01")], date(2024, 8, 1), {})
        self.assertEqual(rows, [])
        self.assertEqual([row["reason"] for row in omitted], ["incomplete_historical_resources", "assets_changed_after_study_date"])

    def test_same_day_ambiguity_is_rejected(self):
        with self.assertRaisesRegex(ValueError, "Ambiguous"):
            build([release(), release(tag="v2024-07-02")], date(2024, 8, 1), {})


if __name__ == "__main__":
    unittest.main()
