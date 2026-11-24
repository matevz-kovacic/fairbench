"""Consumed historical payloads are released without removing source receipts."""

import hashlib
import shutil
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

from . import acquisition


class HistoricalStorageTests(unittest.TestCase):
    def test_required_members_share_one_payload_and_keep_receipts(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            source = root / "borrowed.zip"

            with zipfile.ZipFile(source, "w") as archive:
                archive.writestr("ontology", b"original ontology")
                archive.writestr("profiles", b"original profiles")
                archive.writestr("unused", b"irrelevant" * 10000)

            cache = root / "cache"
            cache.mkdir()
            downloads = []

            def obtain(specification, destination):
                if not destination.exists():
                    downloads.append(destination)
                    shutil.copyfile(source, destination)
                    destination.with_suffix(".download.json").write_text("receipt")

                return destination

            specifications = {name: {"url": "https://example.invalid/archive", "member": name}
                              for name in ("ontology", "profiles")}

            with patch.object(acquisition, "obtain", side_effect=obtain):
                result = acquisition.historical_inputs(specifications, cache)

                with self.assertRaises(KeyError):
                    acquisition.historical_inputs({"bad": specifications["ontology"] | {"member": "absent"}}, cache)

            self.assertEqual(result, {"ontology": b"original ontology", "profiles": b"original profiles"})
            self.assertEqual(len(downloads), 2)  # One per attempt, not one per archive member.
            payload = cache / hashlib.sha256(specifications["ontology"]["url"].encode()).hexdigest()
            self.assertFalse(payload.exists())
            self.assertTrue(payload.with_suffix(".download.json").is_file())
            self.assertTrue(source.is_file())


if __name__ == "__main__":
    unittest.main()
