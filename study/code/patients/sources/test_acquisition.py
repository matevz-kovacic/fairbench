"""Exercise source selection, reuse, publisher verification and incomplete acquisition."""

import copy
import hashlib
import subprocess
import tempfile
import unittest
from datetime import date
from pathlib import Path
from unittest.mock import patch

from common import files, http
from . import initialize, sources, storage


class AcquisitionTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.study_date = date(2026, 10, 23)
        self.providers = [
            {
                "name": "phenopackets",
                "kind": "github_release",
                "repository": "owner/cases",
                "files": ["cases.zip"],
            },
            {
                "name": "backgrounds",
                "kind": "zenodo_record",
                "record": 12,
                "checksums": "SHA256SUMS",
                "files": ["vcfs.tar"],
            },
        ]
        self.payloads = {}
        self.cached = {}
        github_asset = self.asset("https://github.com/owner/cases/releases/download/1/cases.zip", "cases.zip", b"cases")
        github = [{
            "id": 1,
            "tag_name": "1",
            "draft": False,
            "prerelease": False,
            "published_at": "2026-01-01T12:00:00Z",
            "assets": [{
                "name": "cases.zip",
                "browser_download_url": github_asset["url"],
                "size": 5,
                "digest": "sha256:" + github_asset["sha256"],
                "created_at": "2026-01-01T11:59:00Z",
                "updated_at": "2026-01-01T11:59:00Z",
            }],
        }]
        vcf = self.asset("https://zenodo.org/api/records/12/files/vcfs.tar/content", "vcfs.tar", b"background")
        sums = self.asset(
            "https://zenodo.org/api/records/12/files/SHA256SUMS/content",
            "SHA256SUMS",
            (vcf["sha256"] + "  vcfs.tar\n").encode(),
        )
        zenodo_files = [{
            "key": asset["name"],
            "links": {"self": asset["url"]},
            "size": asset["bytes"],
            "checksum": "md5:" + hashlib.md5(self.payloads[asset["url"]]).hexdigest(),
        } for asset in (vcf, sums)]
        zenodo = {"hits": {"hits": [{
            "id": 12,
            "conceptrecid": "10",
            "created": "2026-09-25T00:00:00Z",
            "status": "published",
            "metadata": {"version": "2", "publication_date": "2026-09-25"},
            "files": zenodo_files,
        }]}}
        self.catalogues = {
            sources.catalogue_url(self.providers[0]): github,
            sources.catalogue_url(self.providers[1]): zenodo,
        }

    def asset(self, url, name, payload):
        path = self.root / "raw" / name
        path.parent.mkdir(exist_ok=True)
        path.write_bytes(payload)
        self.payloads[url] = payload
        self.cached[url] = files.identity(path)

        return {"url": url, "name": name, **self.cached[url]}

    def fetch(self, url, path):
        files.write_json(path, self.catalogues[url])
        files.write_json(path.with_name(path.name + ".download.json"), {"source_url": url, "response_headers": ""})

        return path

    def acquire(self):
        with (patch.object(http, "fetch_page", side_effect=self.fetch),
              patch.object(http, "download_file", side_effect=AssertionError("Should reuse existing archives"))):
            return initialize(self.study_date, self.root / "patients", self.providers, self.cached)

    def test_existing_sources_are_verified_then_reused_without_network(self):
        stamps = {url: Path(item["path"]).stat().st_mtime_ns for url, item in self.cached.items()}
        first = self.acquire()
        manifest_bytes = first.manifest.read_bytes()

        with (patch.object(http, "fetch_page", side_effect=AssertionError("Unexpected network access")),
              patch.object(http, "download_file", side_effect=AssertionError("Unexpected download"))):
            second = initialize(self.study_date, self.root / "patients", self.providers, {})

        self.assertEqual(first, second)
        self.assertEqual(manifest_bytes, second.manifest.read_bytes())
        self.assertEqual(stamps, {url: Path(item["path"]).stat().st_mtime_ns for url, item in self.cached.items()})
        self.assertEqual([release.version for release in first.releases], ["1", "2"])
        self.assertFalse(list(first.directory.rglob("*.tmp")))

    def test_same_release_is_reused_across_two_study_dates(self):
        def transfer(request, offset):
            self.assertEqual(offset, 0)
            destination = request["destination"]
            destination.with_name(destination.name + ".tmp").write_bytes(self.payloads[request["url"]])
            destination.with_name(destination.name + ".headers.tmp").write_text("HTTP/1.1 200 OK\n", encoding="ascii")

            return subprocess.CompletedProcess([], 0, b"", b""), {"http_code": 200, "url_effective": request["url"]}

        with patch.object(http, "fetch_page", side_effect=self.fetch), patch.object(http, "_invoke_curl", side_effect=transfer) as network:
            first = initialize(self.study_date, self.root / "patients", self.providers, {})
            second = initialize(date(2026, 10, 24), self.root / "patients", self.providers, {})

        self.assertEqual(network.call_count, 3)
        self.assertNotEqual(first.manifest, second.manifest)
        self.assertEqual(first.releases, second.releases)
        self.assertFalse(list((self.root / "patients").rglob("*.tmp")))

    def test_changed_raw_bytes_are_refused_without_repinning(self):
        handle = self.acquire()
        frozen = handle.manifest.read_bytes()
        handle.releases[0].files[0].path.write_bytes(b"WRONG")

        with self.assertRaisesRegex(ValueError, "changed or disappeared"):
            initialize(self.study_date, self.root / "patients", self.providers, self.cached)

        self.assertEqual(frozen, handle.manifest.read_bytes())

    def test_changed_evidence_or_configuration_is_refused(self):
        handle = self.acquire()
        changed = copy.deepcopy(self.providers)
        changed[0]["repository"] = "different/repository"

        with self.assertRaisesRegex(ValueError, "conflicts"):
            initialize(self.study_date, self.root / "patients", changed, self.cached)

        page = storage.snapshot_path(handle.directory, sources.catalogue_url(self.providers[0]))
        page.write_text("[]", encoding="utf-8")

        with self.assertRaisesRegex(ValueError, "changed or disappeared"):
            initialize(self.study_date, self.root / "patients", self.providers, self.cached)

    def test_incomplete_freeze_cannot_claim_sources_are_ready(self):
        handle = self.acquire()
        manifest = files.read_json(handle.manifest)
        manifest["releases"][1]["files"].pop()
        files.write_json(handle.manifest, manifest)

        with self.assertRaisesRegex(ValueError, "missing or duplicate"):
            initialize(self.study_date, self.root / "patients", self.providers, self.cached)

    def test_publisher_checksum_mismatch_never_publishes_ready_manifest(self):
        rows = self.catalogues[sources.catalogue_url(self.providers[1])]["hits"]["hits"]
        rows[0]["files"][1]["checksum"] = "md5:" + "0" * 32

        with self.assertRaisesRegex(ValueError, "publisher MD5"):
            self.acquire()

        self.assertFalse((self.root / "patients" / self.study_date.isoformat() / "sources.json").exists())

    def test_failed_download_can_be_retried_without_reacquiring_other_files(self):
        missing_url = next(url for url in self.cached if "/vcfs.tar/" in url)
        del self.cached[missing_url]

        with (patch.object(http, "fetch_page", side_effect=self.fetch),
              patch.object(http, "_invoke_curl", side_effect=ValueError("interrupted"))):
            with self.assertRaisesRegex(ValueError, "interrupted"):
                initialize(self.study_date, self.root / "patients", self.providers, self.cached)

        self.assertFalse((self.root / "patients" / self.study_date.isoformat() / "sources.json").exists())

        def complete(request, offset):
            url, path = request["url"], request["destination"]
            self.assertEqual(url, missing_url)
            self.assertEqual(request["expected_sha256"], hashlib.sha256(self.payloads[url]).hexdigest())
            path.with_name(path.name + ".tmp").write_bytes(self.payloads[url])
            path.with_name(path.name + ".headers.tmp").write_text("HTTP/1.1 200 OK\n", encoding="ascii")

            return subprocess.CompletedProcess([], 0, b"", b""), {"http_code": 200, "url_effective": url}

        with patch.object(http, "fetch_page", side_effect=self.fetch), patch.object(http, "_invoke_curl", side_effect=complete) as download:
            handle = initialize(self.study_date, self.root / "patients", self.providers, self.cached)

        download.assert_called_once()
        self.assertTrue(handle.manifest.exists())
        self.assertFalse(list(handle.directory.rglob("*.tmp")))

    def test_new_store_is_independent_of_original_raw_files(self):
        handle = self.acquire()

        for item in self.cached.values():
            Path(item["path"]).unlink()

        with patch.object(http, "_invoke_curl", side_effect=AssertionError("Unexpected transfer")):
            repeated = initialize(self.study_date, self.root / "patients", self.providers, {})

            with patch.object(http, "fetch_page", side_effect=self.fetch):
                later = initialize(date(2026, 10, 24), self.root / "patients", self.providers, {})

        self.assertEqual(handle, repeated)
        self.assertEqual(handle.releases, later.releases)

        for release in handle.releases:
            for item in release.files:
                self.assertTrue(item.path.is_relative_to(self.root / "patients" / "archives"))
