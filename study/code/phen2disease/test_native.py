"""Verify pinned author kernels and temporal behavior on hand-checkable inputs."""

import json
import os
import shutil
import sqlite3
import tempfile
import unittest
from contextlib import closing
from datetime import date
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from common import files
from measurements import ranking
from patients.novelty.classification import classify
from phen2disease import dataset_inspection, dataset_normalization, engine, measurement
from phen2disease.measurement import native
from phen2disease.models import Datasets
from phen2disease.test_normalization import OBO


@unittest.skipUnless(os.environ.get("PHEN2DISEASE_TEST_SOURCES"), "Native tests require the pinned author source files")
class NativeTest(unittest.TestCase):
    def test_explicit_absences_are_recorded_but_never_scored_as_present(self):
        patient = {"hpo_ids": ["HP:0000004"], "excluded_hpo_ids": []}
        with native.session(self.engine, self.snapshot, self.analysis) as model:
            before, _ = native.run(patient, self.snapshot, model)
            after, diagnostics = native.run({**patient, "excluded_hpo_ids": ["HP:0000002"]}, self.snapshot, model)
        self.assertEqual(before, after)
        self.assertEqual(diagnostics["phenotype_input"]["negative_terms_not_used"], ["HP:0000002"])

    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()
        resources = files.read_json(Path(__file__).with_name("resources.json"))
        sources = Path(os.environ["PHEN2DISEASE_TEST_SOURCES"])
        owned = self.root / "2026-10-23" / "engine" / "downloads" / "author"
        owned.mkdir(parents=True)

        for resource in resources["engine"]["files"]:
            source = sources / resource["path"]
            self.assertEqual(files.digest(source), resource["sha256"])
            shutil.copyfile(source, owned / resource["name"])

        with patch("phen2disease.engine.acquisition.obtain", side_effect=lambda resource, _: owned / resource["name"]):
            self.engine = engine.initialize(date(2026, 10, 23), self.root, resources)

        self.obo, self.table = self.root / "hp.obo", self.root / "genes_to_phenotype.txt"
        self.obo.write_text(OBO)
        self.table.write_text("ncbi_gene_id\tgene_symbol\thpo_id\thpo_name\tfrequency\tdisease_id\n"
                              "11\tA\tHP:0000002\tfirst\t-\tOMIM:123456\n"
                              "11\tA\tHP:0000004\tspecific\t-\tOMIM:123456\n"
                              "11\tA\tHP:0000006\tdominant\t-\tOMIM:123456\n"
                              "22\tB\tHP:0000003\tsecond\t-\tOMIM:123457\n"
                              "33\tC\tHP:0000004\tspecific\t-\tORPHA:123456\n")
        self.interval = {"id": "hpo_2024-07-01", "release": "v2024-07-01", "assembly": "hg38", "start_inclusive": "2024-07-01",
                         "resources": {name: {"name": name, "url": "https://example.org/" + name}
                                       for name in ("hp.obo", "genes_to_phenotype.txt")}}
        self.snapshot = dataset_normalization.normalize(self.interval, {"hp.obo": self.obo, "genes_to_phenotype.txt": self.table},
                                                        self.root / "normalized")
        self.analysis = {"similarity_cache_pairs": 10000, "deep_inspection": False}

    def test_released_filtering_lin_and_integrated_gene_scores(self):
        patient = {"excluded_hpo_ids": [], "hpo_ids": ["HP:0000002", "HP:0000004", "HP:0000006", "HP:9999999"]}

        with native.session(self.engine, self.snapshot, self.analysis) as model:
            self.assertEqual(model.patient_diseases["OMIM:123456"], ["HP:0000004"])
            self.assertEqual(model.double_diseases["OMIM:123456"], ["HP:0000002", "HP:0000004"])
            self.assertEqual(model.similarity(("HP:0000002", "HP:0000004")), 0)
            candidates, diagnostics = native.run(patient, self.snapshot, model)
            report, reference = dataset_inspection.inspect(self.snapshot, model)
            checked = dataset_inspection.scores(patient, candidates, model, reference)

        values = {row["id"]: row["score"] for row in candidates}
        self.assertAlmostEqual(values["11"], 1 + 2 / 3)
        self.assertEqual(values["33"], 2)
        self.assertEqual(values["22"], 0)
        self.assertEqual(ranking.rank(candidates, {"entrez_id": "11"}), (2, 3))
        self.assertEqual(ranking.rank(candidates, {"entrez_id": "99"}), (None, 3))
        self.assertEqual(diagnostics["used_hpo_ids"], ["HP:0000004"])
        self.assertEqual(report["status"], "passed")
        self.assertEqual(checked["gene_scores_checked"], 3)
        self.assertIsNone(model.similarity)
        self.assertEqual(model.matrix, {})

    def test_unavailable_phenotypes_do_not_borrow_later_annotations_or_truth(self):
        patient = {"excluded_hpo_ids": [], "hpo_ids": ["HP:9999999"], "truth": {"entrez_id": "99"}}

        with native.session(self.engine, self.snapshot, self.analysis) as model:
            candidates, diagnostics = native.run(patient, self.snapshot, model)

        self.assertEqual({row["id"] for row in candidates}, {"11", "22", "33"})
        self.assertTrue(all(row["score"] == 0 for row in candidates))
        self.assertEqual(diagnostics["unavailable_hpo_ids"], ["HP:9999999"])
        self.assertEqual(diagnostics["positive_score_count"], 0)

    def test_engine_reuse_and_modified_source_detection(self):
        resources = files.read_json(Path(__file__).with_name("resources.json"))

        with patch("phen2disease.engine.acquisition.obtain", side_effect=AssertionError("unexpected acquisition")):
            reused = engine.initialize(date(2026, 10, 23), self.root, resources)

        self.assertEqual(reused.sources, self.engine.sources)
        source = self.engine.sources["Phen2Disease-patient.py"]
        source.write_text(source.read_text(encoding="utf-8") + "\n# changed\n", encoding="utf-8")

        with self.assertRaisesRegex(ValueError, "source changed"):
            engine.initialize(date(2026, 10, 23), self.root, resources)

    def test_zero_information_is_uninformative_and_finite(self):
        self.table.write_text("ncbi_gene_id\tgene_symbol\thpo_id\thpo_name\tfrequency\tdisease_id\n"
                              "11\tA\tHP:0000002\tfirst\t-\tOMIM:123456\n"
                              "11\tA\tHP:0000003\tsecond\t-\tOMIM:123456\n")
        snapshot = dataset_normalization.normalize(self.interval, {"hp.obo": self.obo, "genes_to_phenotype.txt": self.table},
                                                    self.root / "zero-information")

        with native.session(self.engine, snapshot, self.analysis) as model:
            self.assertEqual(model.similarity(("HP:0000002", "HP:0000003")), 0)
            self.assertEqual(model.similarity(("HP:0000002", "HP:0000002")), 1)
            candidates, _ = native.run({"excluded_hpo_ids": [], "hpo_ids": ["HP:0000002"]}, snapshot, model)
            _, reference = dataset_inspection.inspect(snapshot, model)
            dataset_inspection.scores({"excluded_hpo_ids": [], "hpo_ids": ["HP:0000002"]}, candidates, model, reference)

        self.assertEqual(candidates[0]["score"], 0)

    def test_routine_measurements_skip_inspection_and_release_normalized_files(self):
        patient = {"patient_id": "fixture", "assembly": "hg38", "exclusion": "", "diseases": [],
                   "excluded_hpo_ids": [], "hpo_ids": ["HP:0000004"], "truth": {"entrez_id": "11"},
                   "novelty": classify({"diseases": []}, {}),
                   "publication": {"date": "2024-07-05", "lower": "2024-07-05", "upper": "2024-07-05"}}
        manifest = self.root / "fixture.json"
        files.write_json(manifest, {"fixture": True})
        datasets = Datasets(self.root / "datasets", manifest, (self.interval,))
        resources = {"common": SimpleNamespace(patients=SimpleNamespace(manifest=manifest)),
                     "engine": self.engine, "datasets": datasets}
        scratch = self.root / "scratch"
        scratch.mkdir()

        with patch("phen2disease.measurement.catalogue.read", return_value=[patient]), \
                patch("phen2disease.dataset_processing.tempfile.gettempdir", return_value=str(scratch)), \
                patch("phen2disease.acquisition.obtain", side_effect=lambda resource, _: self.root / resource["name"]), \
                patch.object(dataset_inspection, "inspect", side_effect=AssertionError("routine inspection")), \
                patch.object(dataset_inspection, "scores", side_effect=AssertionError("routine score validation")):
            results = measurement.run(resources, {"study_date": date(2026, 10, 23), "analysis": self.analysis}, self.root / "results")

        with closing(sqlite3.connect(results.database)) as connection:
            position, diagnostic = connection.execute("SELECT correct_gene_rank, diagnostics FROM results").fetchone()
            status = json.loads(connection.execute("SELECT status FROM datasets").fetchone()[0])

        self.assertEqual(position, 2)
        self.assertEqual(json.loads(diagnostic)["score_validation"]["status"], "not_run")
        self.assertEqual(status["inspection"]["status"], "not_run")
        self.assertFalse(datasets.directory.exists())
        self.assertEqual(list(scratch.iterdir()), [])

    def test_parentless_term_is_scored_without_an_invented_edge(self):
        self.obo.write_text(OBO + "\n[Term]\nid: HP:0009094\nname: Cleft lower alveolar ridge\n")

        with self.table.open("a") as stream:
            stream.write("44\tD\tHP:0009094\tcleft\t-\tOMIM:4\n")

        snapshot = dataset_normalization.normalize(self.interval, {"hp.obo": self.obo, "genes_to_phenotype.txt": self.table},
                                                    self.root / "isolated")
        patient = {"excluded_hpo_ids": [], "hpo_ids": ["HP:0009094"]}

        with native.session(self.engine, snapshot, self.analysis) as model:
            candidates, _ = native.run(patient, snapshot, model)
            _, reference = dataset_inspection.inspect(snapshot, model)
            dataset_inspection.scores(patient, candidates, model, reference)

        self.assertEqual(snapshot.ontology.parents["HP:0009094"], ())
        self.assertEqual(snapshot.provenance["ontology"]["additional_roots"], ["HP:0009094"])
        self.assertEqual(ranking.rank(candidates, {"entrez_id": "44"}), (1, 4))
        self.assertEqual(next(row["score"] for row in candidates if row["id"] == "44"), 2)


if __name__ == "__main__":
    unittest.main()
