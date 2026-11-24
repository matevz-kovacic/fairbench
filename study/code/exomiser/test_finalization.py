"""Destructive cleanup requires complete, intact results and contained ownership."""

import tempfile
import unittest
from datetime import date
from pathlib import Path
from unittest.mock import Mock

from common import files
from patients.novelty.classification import classify
from measurements import Measurement, planning, storage
from . import finalization


class FinalizationTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()
        self.data = self.root / "data"
        self.owned = self.data / "exomiser" / "owned"
        self.owned.mkdir(parents=True)
        (self.owned / "input").write_bytes(b"must survive failed finalization")
        case = {"patient_id": "p", "assembly": "hg38", "exclusion": "",
                "diseases": [], "novelty": classify({"diseases": []}, {}),
                "publication": {"date": "2020-02-01", "lower": "2020-02-01", "upper": "2020-02-01"}}
        self.plan = planning.build([case], [{"id": "s", "assembly": "hg38", "start_inclusive": "2020-01-01"}], date(2021, 1, 1))
        self.results = storage.initialize(self.data / "exomiser" / "results", self.plan, {})
        self.plans = {name: {"directories": [str(self.owned)]} for name in finalization.OWNERS}
        self.save_plan()

    def save_plan(self):
        files.write_json(self.results.directory / "finalization.json",
                         {"schema": 2, "plans": self.plans, "retained": list(finalization.SHARED),
                          "released": [], "complete": False})

    def finish(self):
        storage.save(self.results, Measurement(**self.plan["jobs"][0], correct_gene_rank=1, candidate_count=2, outcome="ranked",
                                               higher_score_count=0, tied_score_count=1), {})
        storage.finish(self.results)

    def test_incomplete_measurements_prevent_any_cleanup(self):
        storage.finish(self.results)

        with self.assertRaisesRegex(ValueError, "incomplete"):
            finalization.run(self.results, self.data, Mock())

        self.assertTrue(self.owned.exists())

    def test_corrupt_export_prevents_any_cleanup(self):
        self.finish()
        self.results.records.write_text("damaged")

        with self.assertRaisesRegex(ValueError, "export changed"):
            finalization.run(self.results, self.data, Mock())

        self.assertTrue(self.owned.exists())

    def test_all_targets_are_checked_before_first_deletion(self):
        self.finish()
        self.plans["datasets"]["directories"] = [str(self.root)]
        self.save_plan()

        with self.assertRaisesRegex(ValueError, "target"):
            finalization.run(self.results, self.data, Mock())

        self.assertTrue(self.owned.exists())
        self.assertTrue(self.results.records.exists())

    def test_generic_cleanup_cannot_delete_root_or_escape_it(self):
        for path in (self.data, self.root):
            with self.assertRaisesRegex(ValueError, "contained"):
                files.remove_tree(path, root=self.data)

        self.assertTrue(self.owned.exists())

    def test_shared_inputs_and_result_directories_cannot_be_cleanup_targets(self):
        self.finish()
        shared = self.data / "patients"
        shared.mkdir()
        (shared / "patient.vcf").write_bytes(b"shared patient input")
        preserved = self.results.records.read_bytes()

        for target in (shared, self.results.directory, self.results.directory / "nested", self.data / "exomiser"):
            with self.subTest(target=target):
                self.plans["datasets"]["directories"] = [str(target)]
                self.save_plan()

                with self.assertRaisesRegex(ValueError, "target"):
                    finalization.run(self.results, self.data, Mock())

                self.assertTrue(self.owned.exists())
                self.assertEqual((shared / "patient.vcf").read_bytes(), b"shared patient input")
                self.assertEqual(self.results.records.read_bytes(), preserved)

    def test_old_plan_cannot_authorize_shared_data_deletion(self):
        self.finish()
        record = files.read_json(self.results.directory / "finalization.json")
        record["schema"] = 1
        record["plans"].update({name: {"directories": [str(self.data / "patients")]} for name in finalization.SHARED})
        files.write_json(self.results.directory / "finalization.json", record)

        with self.assertRaisesRegex(ValueError, "only Exomiser"):
            finalization.run(self.results, self.data, Mock())

        self.assertTrue(self.owned.exists())
