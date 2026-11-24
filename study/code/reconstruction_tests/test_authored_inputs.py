"""Hold the author-produced inputs to their approved identity and their one use.

No provider distributes these files and no code can regenerate them, so the
release ships them as named exceptions. They must match the approved bytes,
be the only author evidence the profile pins, and load as reviewed first reports.
"""
import json
from pathlib import Path
import unittest

from common import files
from common.data import configuration
from patients.novelty import evidence


RELEASE = Path(__file__).resolve().parents[2]
AUTHORED = json.loads((RELEASE / "code/release_tools/authored-inputs.json").read_text(encoding="utf-8"))["files"]


def pinned():
    return {name: identity for name, identity in configuration.read()["novelty"].items() if name != "gencc"}


class AuthoredInputTests(unittest.TestCase):
    def test_shipped_files_match_their_approved_identity(self):
        for relative, record in AUTHORED.items():
            with self.subTest(file=relative):
                path = RELEASE / relative
                self.assertEqual(path.stat().st_size, record["bytes"])
                self.assertEqual(files.digest(path), record["sha256"])

    def test_profile_pins_exactly_the_authored_files(self):
        approved = {record["profile_key"]: record["sha256"] for record in AUTHORED.values()}
        self.assertEqual({name: identity["sha256"] for name, identity in pinned().items()}, approved)

    def test_gene_audit_loads_every_reviewed_gene_once(self):
        records = evidence.load(pinned())
        audit = [row for row in records if row["source"] == "existing_gene_discovery_audit"]
        self.assertEqual(len(audit), 523)
        self.assertEqual(len({tuple(row["subject"]) for row in audit}), 523)
        self.assertEqual(sum(row["verdict"] == "corrected" for row in audit), 340)
        self.assertEqual(sum(row["verdict"] == "confirmed" for row in audit), 183)
        self.assertTrue(all(row["first_report"] and row["subject"][0] == "gene" and row["reviewer"] for row in audit))

    def test_external_report_adds_the_one_gene_absent_from_the_audit(self):
        records = evidence.load(pinned())
        audited = {tuple(row["subject"]) for row in records if row["source"] == "existing_gene_discovery_audit"}
        external = [row for row in records if row["source"] != "existing_gene_discovery_audit"]
        self.assertEqual([(row["subject"], row["date"], row["first_report"]) for row in external],
                         [(["gene", "HGNC:9772"], "2017-06", True)])
        self.assertNotIn(("gene", "HGNC:9772"), audited)


if __name__ == "__main__":
    unittest.main()
