"""Scientific boundaries, independent ownership and exception-safe processing."""

import csv
import json
import tempfile
import unittest
from datetime import date
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch
from zipfile import ZipFile

from common import downloads, files
from measurements import planning, ranking
from patients.models import PatientInput

from lirical import acquisition, archives, coordinator, dataset_processing, finalization, operations
from lirical.dataset_intervals import catalogue
from lirical.dataset_normalization import associations
from lirical.measurement import native, output


class TemporaryCase(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.root = Path(self.temporary.name).resolve()

    def tearDown(self):
        self.temporary.cleanup()


class WorkspaceTest(TemporaryCase):
    def test_workspace_cleans_interrupt_and_preserves_shared_data(self):
        shared = self.root / "shared.txt"
        shared.write_text("shared")

        with self.assertRaises(KeyboardInterrupt):
            with operations.workspace(self.root, "unit-") as work:
                (work / "worker.bin").write_bytes(b"partial")
                raise KeyboardInterrupt()

        self.assertEqual(list(self.root.iterdir()), [shared])

    def test_cleanup_failure_preserves_primary_exception(self):
        with patch("lirical.operations.files.remove_tree", side_effect=OSError("locked")):
            with self.assertRaisesRegex(ValueError, "primary") as raised:
                with operations.workspace(self.root, "unit-"):
                    raise ValueError("primary")

        self.assertIn("locked", raised.exception.__notes__[0])

    def test_process_terminates_child_before_returning_interrupt(self):
        child = Mock()
        child.wait.side_effect = [KeyboardInterrupt(), 0]

        with patch("lirical.operations.subprocess.Popen", return_value=child):
            with self.assertRaises(KeyboardInterrupt):
                operations.execute(["java"], self.root / "process.log", timeout=30)

        child.terminate.assert_called_once()
        self.assertEqual(child.wait.call_count, 2)

    def test_native_logged_error_cannot_be_a_successful_empty_result(self):
        def launch(*args, **kwargs):
            kwargs["stdout"].write("00:00 [main] ERROR runner - execution failed\n")

            return Mock(wait=Mock(return_value=0))

        with patch("lirical.operations.subprocess.Popen", side_effect=launch):
            with self.assertRaisesRegex(RuntimeError, "execution failed"):
                operations.execute(["java"], self.root / "process.log", timeout=30)

    def test_archive_cleans_partial_file_after_interrupt(self):
        archive = self.root / "source.zip"

        with ZipFile(archive, "w") as writer:
            writer.writestr("nested/file", "contents")

        def interrupt(reading, writing, length):
            writing.write(b"partial")
            raise KeyboardInterrupt()

        with patch("lirical.archives.shutil.copyfileobj", side_effect=interrupt):
            with self.assertRaises(KeyboardInterrupt):
                archives.extract(archive, self.root / "expanded")

        self.assertEqual(list(self.root.iterdir()), [archive])

    def test_archive_rejects_traversal_and_duplicates(self):
        for names in (("../outside",), ("A.txt", "a.txt")):
            with self.subTest(names=names):
                archive = self.root / "source.zip"

                with ZipFile(archive, "w") as writer:
                    for name in names:
                        writer.writestr(name, "contents")

                with self.assertRaises(ValueError):
                    archives.extract(archive, self.root / "expanded")

    def test_archive_reuse_verifies_bytes(self):
        archive = self.root / "source.zip"

        with ZipFile(archive, "w") as writer:
            writer.writestr("nested/file", "contents")

        destination = self.root / "expanded"
        archives.extract(archive, destination)
        archives.extract(archive, destination)
        (destination / "nested/file").write_text("changed")

        with self.assertRaises(ValueError):
            archives.extract(archive, destination)

    def test_extraction_reuses_download_verification(self):
        source = self.root / "source.zip"

        with ZipFile(source, "w") as writer:
            writer.writestr("resource", "contents")

        owned = self.root / "download.zip"
        downloads.import_file("https://example.org/source.zip", source, owned, files.digest(source))
        digest = files.digest

        def without_archive_rescan(path):
            self.assertNotEqual(Path(path), owned)

            return digest(path)

        with patch.object(files, "digest", side_effect=without_archive_rescan):
            archives.extract(owned, self.root / "expanded")

        self.assertEqual((self.root / "expanded" / "resource").read_text(), "contents")

    def test_acquisition_uses_atomic_shared_download_and_pin(self):
        source = self.root / "source"
        source.write_bytes(b"data")
        resource = {"url": "https://example.org/file", "sha256": files.digest(source), "md5": "a" * 32, "bytes": 4}

        with patch("lirical.acquisition.http.download_file", return_value=source) as download:
            self.assertEqual(acquisition.obtain(resource, self.root / "downloads"), source)

        self.assertEqual(download.call_args.kwargs["expected_sha256"], resource["sha256"])
        self.assertEqual(download.call_args.kwargs["expected_md5"], resource["md5"])
        self.assertEqual(download.call_args.kwargs["expected_bytes"], 4)

    def test_snapshot_workspace_cleans_at_each_failure_boundary(self):
        interval = {"id": "fixture", "hpo": {"resources": {}}, "genome": {}}
        datasets = SimpleNamespace(directory=self.root)
        shared = SimpleNamespace(references=SimpleNamespace(gene_identifiers=self.root / "hgnc"))
        workspaces = []

        for stage in ("normalize", "inspect", "consume", "success"):
            with self.subTest(stage=stage):
                def normalize(*args):
                    workspaces.append(args[-1])
                    (args[-1] / "native.bin").write_bytes(b"temporary")

                    if stage == "normalize":
                        raise KeyboardInterrupt()

                    return SimpleNamespace(provenance={})

                inspection = Mock(side_effect=KeyboardInterrupt() if stage == "inspect" else None, return_value={})
                consume = Mock(side_effect=KeyboardInterrupt() if stage == "consume" else None)

                with patch("lirical.dataset_processing.acquisition.obtain", return_value="archive"), \
                        patch("lirical.dataset_processing.dataset_normalization.normalize", side_effect=normalize), \
                        patch("lirical.dataset_processing.dataset_inspection.inspect", inspection):
                    if stage == "success":
                        dataset_processing.process(interval, datasets, None, shared, {"java_memory_gb": 1}, consume, deep_inspection=True)
                        consume.assert_called_once()

                    else:
                        with self.assertRaises(KeyboardInterrupt):
                            dataset_processing.process(interval, datasets, None, shared, {"java_memory_gb": 1}, consume, deep_inspection=True)

                self.assertEqual(list(self.root.iterdir()), [])
                self.assertTrue(workspaces)
                self.assertTrue(all(not path.exists() for path in workspaces))

    def test_routine_processing_skips_inspection_and_cleans_after_consumption(self):
        interval = {"id": "fixture", "hpo": {"resources": {}}, "genome": {}}
        datasets = SimpleNamespace(directory=self.root)
        shared = SimpleNamespace(references=SimpleNamespace(gene_identifiers=self.root / "hgnc"))
        workspaces = []

        for fail in (False, True):
            with self.subTest(fail=fail):
                def normalize(*args):
                    workspaces.append(args[-1])
                    (args[-1] / "native.bin").write_bytes(b"temporary")

                    return SimpleNamespace(provenance={})

                def consume(snapshot, inspection, work):
                    self.assertEqual(inspection["status"], "not_run")
                    self.assertTrue((work / "native.bin").exists())

                    if fail:
                        raise RuntimeError("consumer failed")

                with (patch("lirical.dataset_processing.acquisition.obtain", return_value="archive"),
                      patch("lirical.dataset_processing.dataset_normalization.normalize", side_effect=normalize),
                      patch("lirical.dataset_processing.dataset_inspection.inspect", side_effect=AssertionError("unexpected rescan")) as inspect):
                    if fail:
                        with self.assertRaisesRegex(RuntimeError, "consumer failed"):
                            dataset_processing.process(interval, datasets, None, shared, {}, consume)

                    else:
                        report = dataset_processing.process(interval, datasets, None, shared, {}, consume)
                        self.assertEqual(report["inspection"]["status"], "not_run")
                        self.assertTrue(report["temporary_data_removed"])

                inspect.assert_not_called()
                self.assertEqual(list(self.root.iterdir()), [])
                self.assertTrue(workspaces)
                self.assertTrue(all(not path.exists() for path in workspaces))

    def test_finalization_rejects_patient_exomiser_and_results_paths(self):
        data = self.root / "data"
        results = self.root / "results"

        for target in (data / "patients", data / "exomiser", results, data / "lirical"):
            with self.subTest(target=target), self.assertRaises(ValueError):
                finalization._validate({"directories": [str(target)]}, results, data)

    def test_native_wrapper_cleans_malformed_output(self):
        vcf = self.root / "patient.vcf"
        vcf.write_text("fixture")
        patient = PatientInput("case", "hg38", "FEMALE", ("HP:0000001",), vcf, self.root / "receipt", files.digest(vcf), ())
        snapshot = SimpleNamespace(directory=self.root, variants=self.root / "alleles", clinvar=self.root / "clinvar")
        engine = SimpleNamespace(jar=self.root / "lirical.jar", version="2.4.1")

        def execute(arguments, log, **kwargs):
            (log.parent / "result.json").write_text("invalid JSON")

            return "Writing out the results"

        settings = {"java_memory_gb": 1, "parallelism": 1, "timeout_seconds": 1, "transcripts": "REFSEQ", "validation_policy": "LENIENT"}

        with patch("lirical.measurement.native.operations.execute", side_effect=execute):
            with self.assertRaises(ValueError):
                native.run(patient, snapshot, engine, settings, self.root)

        self.assertEqual(list(self.root.iterdir()), [vcf])


class ScientificContractTest(TemporaryCase):
    def test_association_conversion_preserves_pairs_and_polygenic_type(self):
        source, destination = self.root / "source.tsv", self.root / "mim2gene"
        source.write_text("ncbi_gene_id\tdisease_id\tassociation_type\tsource\n"
                          "NCBIGene:1\tOMIM:123456\tMENDELIAN\thistorical\n"
                          "NCBIGene:2\tOMIM:123456\tPOLYGENIC\thistorical\n"
                          "NCBIGene:3\tORPHA:123\tMENDELIAN\thistorical\n", encoding="utf-8")
        report = associations.convert(source, destination)

        with destination.open(encoding="utf-8") as stream:
            rows = list(csv.reader(stream, delimiter="\t"))

        self.assertEqual([row[:3] for row in rows[1:]], [["123456", "1", "phenotype"], ["123456", "2", "phenotype"]])
        self.assertEqual(rows[2][5], "susceptibility")
        self.assertEqual(report["excluded_non_omim_rows"], 1)
        self.assertFalse(destination.with_suffix(".tmp").exists())

    def test_unknown_association_types_are_not_silently_converted(self):
        path = self.root / "source.tsv"
        path.write_text("ncbi_gene_id\tdisease_id\tassociation_type\tsource\n1\tOMIM:123456\tUNSUPPORTED\tx\n")

        with self.assertRaises(ValueError):
            associations.convert(path, self.root / "output")

    def test_genes_are_deduplicated_and_ties_keep_competition_rank(self):
        def diagnosis(disease, gene, score):
            return {"diseaseId": disease, "posttestProbability": score, "genotypeLR": {"geneId": {"id": gene}}}

        rows = [diagnosis("OMIM:111111", "NCBIGene:1", .5), diagnosis("OMIM:111112", "NCBIGene:1", .9),
                diagnosis("OMIM:111113", "NCBIGene:2", .9), diagnosis("OMIM:111114", "NCBIGene:3", .2)]
        candidates = output.aggregate(rows)
        self.assertEqual(ranking.rank(candidates, {"entrez_id": "2"}), (1, 3))
        self.assertEqual(ranking.rank(candidates, {"entrez_id": "3"}), (3, 3))
        self.assertEqual(ranking.rank(candidates, {"entrez_id": "4"}), (None, 3))

    def test_invalid_native_scores_and_duplicate_diagnoses_fail(self):
        for score in (float("nan"), float("inf"), -1, 1.1, True):
            with self.subTest(score=score), self.assertRaises(ValueError):
                output.aggregate([{"diseaseId": "OMIM:111111", "posttestProbability": score}])

        row = {"diseaseId": "OMIM:111111", "posttestProbability": .5}

        with self.assertRaises(ValueError):
            output.aggregate([row, row])

    def test_timeline_changes_when_either_component_changes(self):
        hpo = [{"id": "h1", "available_at": "2024-06-01"}, {"id": "h2", "available_at": "2024-08-01"}]
        genomes = [{"id": "g1", "assembly": "hg38", "available_at": "2024-07-01"},
                   {"id": "g2", "assembly": "hg38", "available_at": "2024-09-01"}]
        states = catalogue.build(hpo, genomes, date(2024, 8, 15))
        self.assertEqual([(s["hpo"]["id"], s["genome"]["id"]) for s in states], [("h1", "g1"), ("h2", "g1")])

    def test_incomplete_or_replaced_historical_assets_are_excluded(self):
        release = {"draft": False, "prerelease": False, "published_at": "2024-01-01T00:00:00Z",
                   "tag_name": "v2024-01-01", "html_url": "https://example.org/release", "assets": []}
        rows, omitted = catalogue.hpo_releases([release], date(2024, 12, 31))
        self.assertEqual(rows, [])
        self.assertEqual(omitted[0]["reason"], "incomplete_historical_resources")
        release["assets"] = [{"name": name, "created_at": "2024-01-01", "updated_at": "2025-01-01",
                              "browser_download_url": "https://example.org/" + name, "size": 1} for name in catalogue.REQUIRED]
        rows, omitted = catalogue.hpo_releases([release], date(2024, 12, 31))
        self.assertEqual(rows, [])
        self.assertEqual(omitted[0]["reason"], "assets_changed_after_study_date")

    def test_no_snapshot_before_publication_is_excluded(self):
        states = [{"id": "first", "assembly": "hg38", "start_inclusive": "2024-07-01"}]
        patient = {"patient_id": "case", "assembly": "hg38", "publication": {"date": "2024-07-01",
                   "lower": "2024-07-01", "upper": "2024-07-01"}}
        plan = planning.build([patient], states, date(2024, 12, 31))
        self.assertEqual(plan["exclusions"], [{"patient_id": "case", "reason": "no_prepublication_snapshot"}])


if __name__ == "__main__":
    unittest.main()
