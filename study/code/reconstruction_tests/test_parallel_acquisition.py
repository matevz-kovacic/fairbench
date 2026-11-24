"""Real HTTP and process-level checks of the exported acquisition paths.

Fixtures are synthetic. Barriers/active request counts demonstrate concurrency;
timings alone would be flaky evidence. Native normalizers are mocked ONLY where
the fixture deliberately isn't a scientific archive. Their inputs are checked.
"""
from contextlib import contextmanager
from concurrent.futures import ThreadPoolExecutor
from datetime import date
import hashlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import importlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import time
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from common import download_limits, http, parallel_acquisition
from patients.sources import acquisition


class AcquisitionTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        env = patch.dict(os.environ, {"FAIRBENCH_PARALLEL_DOWNLOADS": "1",
                        "FAIRBENCH_DOWNLOAD_CONTROL": str(self.root / "control"),
                        "FAIRBENCH_DOWNLOAD_FILES": "4", "FAIRBENCH_DOWNLOADS_PER_HOST": "2",
                        "FAIRBENCH_DOWNLOAD_RESERVE_BYTES": "0", "FAIRBENCH_DOWNLOAD_WAIT_SECONDS": "10"})
        env.start()
        self.addCleanup(env.stop)
        self.payload = b"a synthetic upstream file\n" * 100
        self.digest = hashlib.sha256(self.payload).hexdigest()
        self.lock = threading.Lock()
        self.active = self.peak = self.gets = 0
        owner = self

        class Handler(BaseHTTPRequestHandler):
            def do_HEAD(self):
                self.send_response(200)
                self.send_header("Content-Length", str(len(owner.payload)))
                self.end_headers()

            def do_GET(self):
                with owner.lock:
                    owner.active += 1
                    owner.peak = max(owner.peak, owner.active)
                    owner.gets += 1
                try:
                    self.send_response(200)
                    self.send_header("Content-Length", str(len(owner.payload)))
                    self.end_headers()
                    time.sleep(0.15)
                    self.wfile.write(owner.payload)
                finally:
                    with owner.lock:
                        owner.active -= 1

            def log_message(self, *args):
                pass

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(thread.join)
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)
        self.url = f"http://127.0.0.1:{self.server.server_port}/"

    def resources(self, names=("a", "b")):
        return {name: {"url": self.url + name, "sha256": self.digest,
                       "bytes": len(self.payload)} for name in names}

    def fetch(self, name):
        return http.download_file(self.url + name, self.root / name,
                                  expected_sha256=self.digest, expected_bytes=len(self.payload))

    def test_common_patient_archives_overlap_and_keep_original_order(self):
        assets = [{"name": name, **spec} for name, spec in self.resources().items()]
        results = acquisition.acquire({"files": ["a", "b"]}, {"files": assets}, self.root, {})
        self.assertEqual([row["name"] for row in results], ["a", "b"])
        self.assertEqual(self.peak, 2)
        for row in results:
            self.assertEqual(Path(row["path"]).read_bytes(), self.payload)

    def test_common_references_overlap(self):
        from patients import references
        source = self.root / "source"
        source.write_text("fixture")
        settings = {"gene_identifiers_date": "2020-01-01", "gene_identifiers_url": self.url + "genes",
                    "gene_identifiers_sha256": self.digest, "reference_url": self.url + "genome",
                    "reference_compressed_sha256": self.digest, "reference_sha256": "fixture",
                    "reference_index_sha256": "fixture", "normalizer": ["fixture"]}
        def genome(archive, target, *args):
            self.assertEqual(archive.read_bytes(), self.payload)
            target.write_text("fixture reference")
            index = target.with_suffix(".fai")
            index.write_text("fixture index")
            return target, index
        def publications(ids, directory, fetch, reporter):
            target = directory / "dates"
            target.write_text("fixture dates")
            return target, []
        with patch.object(references.source_files, "find", return_value=SimpleNamespace(path=source, sha256="fixture")), \
             patch.object(references.genome, "prepare", side_effect=genome), \
             patch.object(references.publications, "identifiers", return_value=[]), \
             patch.object(references.publications, "acquire", side_effect=publications):
            references.initialize(date(2020, 2, 1), self.root, None, settings, http.download_file, http.fetch_page)
        self.assertEqual(self.peak, 2)

    def test_three_hpo_method_paths_overlap_before_normalization(self):
        for name in ("phrank", "phen2disease", "lirical"):
            with self.subTest(system=name):
                self.peak = 0
                module = importlib.import_module(name + ".dataset_processing")
                directory = self.root / name
                datasets = SimpleNamespace(directory=directory)
                interval = {"id": "fixture", "resources": self.resources()}
                snapshot = SimpleNamespace(provenance={})
                def normalize(interval, acquired, *args):
                    self.assertEqual(list(acquired), ["a", "b"])
                    self.assertTrue(all(path.read_bytes() == self.payload for path in acquired.values()))
                    return snapshot
                with patch.object(module.dataset_normalization, "normalize", side_effect=normalize), \
                     patch.object(module.dataset_normalization, "release", create=True):
                    if name == "lirical":
                        interval = {"id": "fixture", "hpo": {"resources": {"a": self.resources()["a"]}},
                                    "genome": self.resources()["b"]}
                        # LIRICAL names the second resource genome.
                        def normalize_lirical(interval, acquired, *args):
                            self.assertEqual(list(acquired), ["a", "genome"])
                            self.assertTrue(all(path.read_bytes() == self.payload for path in acquired.values()))
                            return snapshot
                        module.dataset_normalization.normalize.side_effect = normalize_lirical
                        shared = SimpleNamespace(references=SimpleNamespace(gene_identifiers="fixture"))
                        module.process(interval, datasets, None, shared, {}, lambda *a: None)
                    else:
                        module.process(interval, datasets, lambda *a: None)
                self.assertEqual(self.peak, 2)

    def test_exomiser_prefetch_overlaps_but_extraction_stays_ordered(self):
        from exomiser.dataset_processing import acquisition as exo
        components = [{"release": "fixture", "component": name, "sha256": self.digest,
                       "download_urls": [self.url + name]} for name in ("genome", "phenotype")]
        interval = dict(zip(("genome", "phenotype"), components))
        workspace = {"downloads": self.root / "downloads", "reports": self.root / "reports"}
        engine = {"local_sources": {}}
        seen = []
        def extract(component, engine, workspace, **kwargs):
            self.assertEqual(self.gets, 2)
            seen.append(component["component"])
            path, _, _ = exo._archive(component, engine, workspace)
            self.assertEqual(path.read_bytes(), self.payload)
            return [], {"component": component["component"]}
        with patch.object(exo, "_component", side_effect=extract):
            exo.acquire(interval, engine, workspace)
        self.assertEqual(self.peak, 2)
        self.assertEqual(seen, ["genome", "phenotype"])
        self.assertEqual(self.gets, 2)

    def test_duplicate_destination_has_one_writer(self):
        result = parallel_acquisition.ordered(self.fetch, ["same", "same"])
        self.assertEqual(result[0], result[1])
        self.assertEqual(self.gets, 1)

    def test_reassessment_archives_parallelize_and_deduplicate_members(self):
        for name in ("lirical", "phen2disease"):
            with self.subTest(system=name):
                self.peak = self.gets = 0
                module = importlib.import_module("original_benchmarks." + name + ".acquisition")
                directory = self.root / name
                specs = {"one": self.resources()["a"], "two": self.resources()["b"],
                         "another_member": self.resources()["a"] | {"member": "different"}}
                def extract(spec, folder):
                    path = folder / hashlib.sha256(spec["url"].encode()).hexdigest()
                    self.assertEqual(path.read_bytes(), self.payload)
                    return self.payload
                with patch.object(module, "historical", side_effect=extract):
                    result = module.historical_inputs(specs, directory)
                self.assertEqual(list(result), list(specs))
                self.assertEqual(self.peak, 2)
                self.assertEqual(self.gets, 2)
                self.assertFalse(any(path.is_file() and len(path.name) == 64 for path in directory.iterdir()))

    def test_exomiser_reassessment_prefetch_uses_shared_admission(self):
        from original_benchmarks.exomiser.fairbench import downloads
        from original_benchmarks.exomiser import transfers
        components = [{"release": "fixture", "component": name, "sha256": self.digest,
                       "url": self.url + name, "download_urls": [self.url + name]} for name in ("genome", "phenotype")]
        state = {"id": "fixture", **dict(zip(("genome", "phenotype"), components))}
        progress = SimpleNamespace(update=lambda *a, **kw: None)
        def entity(component, metadata):
            return {"url": component["url"], "sha256": self.digest, "bytes": len(self.payload)}
        # Exercise the real caller and admission wrapper, substituting only
        # Exomiser's range body (already covered by its original transfer suite).
        def body(spec, destination, reporter):
            return http.download_file(spec["url"], destination, expected_sha256=spec["sha256"], expected_bytes=spec["bytes"])
        with patch.object(downloads.dataset_intervals, "probe", return_value={}), \
             patch.object(downloads, "entity", side_effect=entity), patch.object(transfers, "_obtain", side_effect=body):
            downloads.acquire(state, self.root / "archives", self.root / "evidence", progress)
        self.assertEqual(self.peak, 2)
        self.assertEqual(self.gets, 2)

    def test_per_host_limit_applies_across_processes(self):
        os.environ["FAIRBENCH_DOWNLOADS_PER_HOST"] = "1"
        script = "from common import http; import sys; http.download_file(sys.argv[1], sys.argv[2], expected_sha256=sys.argv[3], expected_bytes=int(sys.argv[4]))"
        processes = [subprocess.Popen([sys.executable, "-c", script, self.url + str(i), str(self.root / str(i)),
                                      self.digest, str(len(self.payload))], stdout=subprocess.PIPE, stderr=subprocess.PIPE)
                     for i in range(3)]
        for process in processes:
            out, err = process.communicate(timeout=20)
            self.assertEqual(process.returncode, 0, err.decode())
        self.assertEqual(self.peak, 1)
        self.assertEqual(self.gets, 3)

    def test_global_limit_allows_different_hosts_but_caps_total(self):
        os.environ["FAIRBENCH_DOWNLOAD_FILES"] = "2"
        os.environ["FAIRBENCH_DOWNLOADS_PER_HOST"] = "1"
        def download(i):
            host = "localhost" if i % 2 else "127.0.0.1"
            return http.download_file(self.url.replace("127.0.0.1", host) + str(i), self.root / str(i),
                                      expected_sha256=self.digest, expected_bytes=len(self.payload))
        parallel_acquisition.ordered(download, range(4))
        self.assertEqual(self.peak, 2)

    def test_low_space_stops_before_payload(self):
        with patch.object(download_limits.shutil, "disk_usage", return_value=SimpleNamespace(free=10)):
            with self.assertRaisesRegex(ValueError, "Insufficient download space"):
                self.fetch("blocked")
        self.assertEqual(self.gets, 0)

    def test_crashed_owner_releases_admission(self):
        script = "from common.download_limits import guard; from pathlib import Path; import os,sys;\nwith guard({'url':sys.argv[1], 'destination':Path(sys.argv[2]), 'expected_bytes':1}): os._exit(9)"
        result = subprocess.run([sys.executable, "-c", script, self.url, str(self.root / "dead")], capture_output=True)
        self.assertEqual(result.returncode, 9, result.stderr.decode())
        os.environ["FAIRBENCH_DOWNLOAD_FILES"] = "1"
        self.fetch("after")
        self.assertEqual(self.gets, 1)

    def test_nested_verification_does_not_deadlock(self):
        request = {"url": self.url + "nested", "destination": self.root / "nested", "expected_bytes": len(self.payload)}
        with download_limits.guard(request):
            self.fetch("nested")
        with download_limits.guard(request):
            self.fetch("nested")
        self.assertEqual(self.gets, 1)


if __name__ == "__main__":
    unittest.main()
