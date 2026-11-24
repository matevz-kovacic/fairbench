"""Checks that packaging cannot hide data or silently upgrade a partial run."""
import contextlib
import hashlib
import io
import json
from pathlib import Path
import tempfile
import unittest

import control
from build_candidate import compose


class ReleaseChecks(unittest.TestCase):
    def test_shared_image_has_exactly_one_builder(self):
        services=compose()['services']
        for image in {s['image'] for s in services.values()}:
            owners=[name for name,s in services.items() if s['image']==image and 'build' in s]
            self.assertEqual(len(owners),1,(image,owners))

    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        (self.root / "code").mkdir()
        (self.root / "code/example.py").write_bytes(b"print('synthetic fixture')\n")
        self.seal()

    def seal(self):
        files = {}
        for p in self.root.rglob("*"):
            if p.is_file() and p.name != "code-manifest.json" and p.relative_to(self.root).parts[0] != 'results':
                files[p.relative_to(self.root).as_posix()] = {"bytes": p.stat().st_size, "sha256": hashlib.sha256(p.read_bytes()).hexdigest()}
        (self.root / "code-manifest.json").write_text(json.dumps({"files": files}))

    def test_pristine_source(self):
        self.assertEqual(control.check(self.root)["files"], 1)

    def test_freeze_rejects_replacing_plan_after_scoring_boundary(self):
        plan=self.root/'code/release_tools/rerun-plan.json'
        plan.parent.mkdir();plan.write_text('{"synthetic":true}')
        self.seal();first=control.freeze(self.root,self.root/'results')
        self.assertEqual(control.freeze(self.root,self.root/'results'),first)
        plan.write_text('{"synthetic":"changed"}');self.seal()
        with self.assertRaisesRegex(ValueError,'Frozen rerun plan differs'):
            control.freeze(self.root,self.root/'results')

    def test_changed_source_rejected(self):
        (self.root / "code/example.py").write_text("changed")
        with self.assertRaisesRegex(ValueError, "identity"):
            control.check(self.root)

    def test_extra_source_rejected(self):
        (self.root / "code/extra.py").write_text("pass")
        with self.assertRaisesRegex(ValueError, "coverage"):
            control.check(self.root)

    def test_missing_source_rejected(self):
        (self.root / "code/example.py").unlink()
        with self.assertRaisesRegex(ValueError, "coverage"):
            control.check(self.root)

    def test_even_manifested_dataset_is_rejected(self):
        (self.root / "code/data.npz").write_bytes(b"not permitted")
        self.seal()
        with self.assertRaisesRegex(ValueError, "Scientific data"):
            control.check(self.root)

    def test_large_source_rejected(self):
        (self.root / "code/example.py").write_bytes(b"x" * (1024 * 1024))
        self.seal()
        with self.assertRaisesRegex(ValueError, "Oversized"):
            control.check(self.root)

    def test_generated_results_do_not_change_source_identity(self):
        (self.root / "results").mkdir()
        (self.root / "results/new.sqlite").write_bytes(b"synthetic result")
        self.assertEqual(control.check(self.root)["files"], 1)

    def test_preflight_stops_unfinished_work(self):
        with contextlib.redirect_stderr(io.StringIO()) as output:
            code = control.preflight({"gates": [{"id": "missing", "scope": ["prepare"], "reason": "no upstream producer"}]}, "prepare")
        self.assertEqual(code, 2)
        self.assertIn("no upstream producer", output.getvalue())

    def test_all_checks_every_scientific_gate(self):
        with contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(control.preflight({"gates": [{"id": "source", "scope": ["proof"], "reason": "unresolved"}]}, "all"), 2)

    def test_native_mounts_never_import_workstation_data(self):
        for service in compose()["services"].values():
            for mount in service.get("volumes", []):
                self.assertNotIn(":/host/data", mount)
                self.assertNotIn("server-2026", mount)
                self.assertNotIn("docker.sock", mount)

    def test_main_patients_read_only_except_preparation(self):
        for name in ("exomiser", "lirical", "phrank", "phen2disease"):
            self.assertIn("./data/patients:/app/data/patients:ro", compose()["services"][name]["volumes"])

    def test_no_legacy_image_is_a_service_dependency(self):
        services=compose()["services"]
        built={s['image'] for s in services.values() if 'build' in s}
        for service in services.values():
            self.assertIn(service['image'], built)
            self.assertTrue(service["image"].startswith("fairbench-release-"))

    def test_all_native_services_share_parallel_download_limits(self):
        for name, service in compose()["services"].items():
            if name in ("reviewer", "analysis", "source-proof"):
                continue
            self.assertEqual(service["environment"]["FAIRBENCH_PARALLEL_DOWNLOADS"], "1")
            self.assertEqual(service["environment"]["FAIRBENCH_DOWNLOAD_CONTROL"], "/download-control")
            self.assertIn("./data/control/downloads:/download-control", service["volumes"])


if __name__ == "__main__":
    unittest.main()
