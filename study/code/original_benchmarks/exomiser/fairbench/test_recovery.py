"""Scientific identity, interrupted checkpoint export and skipped completed work."""

from contextlib import contextmanager
import copy
import hashlib
import json
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch
import zipfile

from common import files

from . import baseline, execution, measurement, planning, recovery, snapshots
from . import test_fairbench as fixtures


class RecoveryTests(unittest.TestCase):
    def setUp(self):
        fixtures.EvidenceAndPipelineTest.setUp(self)
        self.original = baseline.initialize(self.settings)
        self.plan = planning.build(self.original, self.original["catalogue"], self.settings)
        self.study = SimpleNamespace(directory=self.directory / "fairbench", reporter=Mock(), dry_run=False)
        self.study.directory.mkdir()
        execution.prepare(self.settings, self.study, self.original, self.plan)
        projected = self.root / "scores.json"
        fixtures.projected(projected, [{"geneIdentifier": {"geneId": "ENSG1"}, "geneSymbol": "CAUSAL", "combinedScore": 0.8}])
        self.row = measurement.record(self.plan["jobs"][0], projected)
        evidence = self.study.directory / "states" / self.row["snapshot_id"]

        for name in ("acquisition.json", "normalization.json", "inspection.json"):
            files.write_json(evidence / name, {"interval": self.plan["jobs"][0]["state"], "status": "not_run"})

        (self.study.directory / "measurements.jsonl").write_text(json.dumps(self.row) + "\n", encoding="utf-8")

    def read(self):
        return recovery.read(self.settings, self.study.directory, self.original, self.plan)

    def test_legacy_recovery_preserves_original_and_records_its_limit(self):
        original = {p.name: files.digest(p) for p in self.directory.iterdir() if p.is_file()}
        previous = files.digest(self.study.directory / "measurements.jsonl")
        saved = execution.prepare(self.settings, self.study, self.original, self.plan, resume=True)
        self.assertEqual(saved, [self.row])
        receipt = files.read_json(self.study.directory / "continuations/0001/receipt.json")
        self.assertEqual(receipt["source"], "legacy_jsonl")
        self.assertIn("does not retroactively", receipt["legacy_limit"])
        self.assertEqual(files.digest(self.study.directory / "continuations/0001/measurements.jsonl"), previous)
        self.assertEqual(original, {p.name: files.digest(p) for p in self.directory.iterdir() if p.is_file()})
        self.assertEqual(self.read(), ([self.row], "atomic_checkpoint"))

    def test_mismatched_plan_preserves_all_existing_results(self):
        files.write_json(self.study.directory / "complete.json", {"status": "old"})
        self.plan["jobs"][0]["patient"]["input_sha256"] = "different"

        with self.assertRaisesRegex(ValueError, "plan changed"):
            execution.prepare(self.settings, self.study, self.original, self.plan, resume=True)

        self.assertTrue((self.study.directory / "complete.json").is_file())
        self.assertFalse((self.study.directory / "continuations").exists())

    def test_changed_original_evidence_is_rejected(self):
        self.original["evidence_sha256"] = "different"

        with self.assertRaisesRegex(ValueError, "original_evidence_sha256"):
            self.read()

    def test_checkpoint_survives_interrupted_jsonl_export(self):
        recovery.save(self.study.directory, [self.row])
        (self.study.directory / "measurements.jsonl").write_text("interrupted export", encoding="utf-8")
        self.assertEqual(self.read(), ([self.row], "atomic_checkpoint"))

    def test_changed_checkpoint_rank_is_rejected(self):
        recovery.save(self.study.directory, [self.row])
        path = self.study.directory / "checkpoint.json"
        saved = files.read_json(path)
        saved["records"][0]["fairbench_rank"] = 99
        files.write_json(path, saved)

        with self.assertRaisesRegex(ValueError, "checkpoint content"):
            self.read()

    def test_duplicate_and_unscheduled_and_invalid_rank_records_are_rejected(self):
        for rows in ([self.row, self.row], [{**self.row, "patient_id": "other"}],
                     [{**self.row, "fairbench_rank": 2}], [{**self.row, "fairbench_causal_gene_absent": True}]):
            with self.subTest(rows=rows), self.assertRaises(ValueError):
                recovery._validate(rows, self.plan)

    def test_missing_source_evidence_is_not_silently_accepted(self):
        (self.study.directory / "states" / self.row["snapshot_id"] / "normalization.json").unlink()

        with self.assertRaisesRegex(ValueError, "missing historical source evidence"):
            self.read()

    def test_different_source_state_is_rejected(self):
        evidence = self.study.directory / "states" / self.row["snapshot_id"]
        files.write_json(evidence / "normalization.json", {"interval": {"id": "another-state"}})

        with self.assertRaisesRegex(ValueError, "source evidence differs"):
            self.read()

    def test_failed_inspection_is_rejected(self):
        evidence = self.study.directory / "states" / self.row["snapshot_id"]
        files.write_json(evidence / "inspection.json", {"status": "failed"})

        with self.assertRaisesRegex(ValueError, "inspection policy differs"):
            self.read()

    def test_changed_scientific_source_and_record_scoring_are_rejected(self):
        original_archive = self.study.directory / "implementation.zip"

        for name in ("exomiser/dataset_normalization/variants.py", "original_benchmarks/exomiser/fairbench/measurement.py"):
            with self.subTest(name=name):
                altered = self.root / "altered.zip"

                with zipfile.ZipFile(original_archive) as source, zipfile.ZipFile(altered, "w") as output:
                    for item in source.infolist():
                        data = source.read(item.filename)

                        if item.filename == name:
                            data += b"\n# modified science\n" if "variants.py" in name else b"\ndef record(job, path):\n    return {}\n"
                            if "measurement.py" in name:
                                data = data.replace(b"def record(job, path):", b"def previous_record(job, path):", 1)

                        output.writestr(item.filename, data)

                with self.assertRaisesRegex(ValueError, "scientific implementation changed|record scoring changed"):
                    recovery._implementation(altered)

    def test_new_scientific_module_cannot_silently_shrink_contract(self):
        with patch.object(recovery, "ROOT", self.root):
            with self.assertRaisesRegex(ValueError, "inventory changed"):
                recovery._implementation(self.study.directory / "implementation.zip")

    def test_only_the_explicit_transport_source_pair_is_accepted(self):
        name = "original_benchmarks/exomiser/network.py"
        prior = b"# prior reviewed transport fixture\n"
        current = (recovery.ROOT / name).read_bytes()
        archive = self.root / "prior-transport.zip"

        with zipfile.ZipFile(self.study.directory / "implementation.zip") as source, zipfile.ZipFile(archive, "w") as target:
            for item in source.infolist():
                target.writestr(item.filename, prior if item.filename == name else source.read(item.filename))

        pair = (hashlib.sha256(prior).hexdigest(), hashlib.sha256(current).hexdigest())

        with patch.dict(recovery.TRANSPORT_REPAIRS, {name: pair}):
            accepted = recovery._implementation(archive)
            self.assertEqual(accepted, [{"path": name, "previous_sha256": pair[0], "current_sha256": pair[1]}])

        for wrong_pair in (("0" * 64, pair[1]), (pair[0], "0" * 64)):
            with patch.dict(recovery.TRANSPORT_REPAIRS, {name: wrong_pair}):
                with self.assertRaisesRegex(ValueError, "scientific implementation changed"):
                    recovery._implementation(archive)

    def test_transport_allowlist_is_bound_to_the_shipped_patch(self):
        for name, pair in recovery.TRANSPORT_REPAIRS.items():
            self.assertEqual(hashlib.sha256((recovery.ROOT / name).read_bytes()).hexdigest(), pair[1])

    def test_completed_states_are_not_acquired_or_executed_again(self):
        with patch.object(snapshots, "prepared") as prepare, patch.object(baseline, "extract") as extract:
            rows = measurement.run(self.settings, self.study, {}, self.plan, saved=[self.row])

        self.assertEqual(rows, [self.row])
        prepare.assert_not_called()
        extract.assert_not_called()

    def test_remaining_patient_is_executed_and_still_paired_with_saved_patient(self):
        pending = copy.deepcopy(self.plan["jobs"][0])
        pending["patient"]["patient_id"] = "pending"
        pending["state"]["id"] = "pending-state"
        plan = {**self.plan, "jobs": [self.plan["jobs"][0], pending]}
        native_rows = [{"geneIdentifier": {"geneId": "ENSG1"}, "geneSymbol": "CAUSAL", "combinedScore": 0.9}]

        @contextmanager
        def prepared(state, engine, settings, study, **options):
            self.assertEqual(state["id"], "pending-state")
            yield {}, {"work": self.root / "work"}

        @contextmanager
        def evaluated(engine, patients, identifiers, work, reporter, log):
            self.assertEqual(identifiers, ["pending"])
            path = self.root / "pending.json"
            fixtures.projected(path, native_rows)
            yield {"pending": path}, {}

        with patch.object(snapshots, "prepared", side_effect=prepared), \
             patch.object(baseline, "extract", return_value=object()) as extract, \
             patch.object(measurement.native, "evaluate", side_effect=evaluated):
            rows = measurement.run(self.settings, self.study, {}, plan, saved=[self.row])

        self.assertEqual(extract.call_args.args[1], [pending["patient"]])
        self.assertEqual([row["patient_id"] for row in rows], ["case", "pending"])
        self.assertEqual(rows[0], self.row)
        self.assertEqual(files.read_json(self.study.directory / "checkpoint.json")["records"], rows)

    def test_default_fresh_run_clears_continuation_and_measurements(self):
        execution.prepare(self.settings, self.study, self.original, self.plan, resume=True)
        self.assertEqual(execution.prepare(self.settings, self.study, self.original, self.plan), [])
        self.assertFalse((self.study.directory / "continuations").exists())
        self.assertFalse((self.study.directory / "checkpoint.json").exists())
        self.assertFalse((self.study.directory / "measurements.jsonl").exists())


if __name__ == "__main__":
    unittest.main()
