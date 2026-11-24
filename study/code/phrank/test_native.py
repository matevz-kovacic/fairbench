"""Exercise the exact author source against a hand-calculated multi-parent DAG.

Set PHRANK_TEST_ARCHIVE to the verified 1.6 sdist for this native integration test.
The Docker validation command supplies it; ordinary offline unit discovery skips it.
"""

import math
import json
import os
import shutil
import sqlite3
import sys
import tempfile
import unittest
from contextlib import closing
from datetime import date
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from common import files
from measurements import ranking
from phrank import dataset_inspection, dataset_normalization, engine, measurement
from phrank.measurement import native
from phrank.models import Datasets
from phrank.test_normalization import OBO
from patients.novelty.classification import classify


@unittest.skipUnless(os.environ.get("PHRANK_TEST_ARCHIVE"), "Native test requires the pinned author sdist")
class NativeTest(unittest.TestCase):
    def test_explicit_absences_are_recorded_but_never_scored_as_present(self):
        patient = {"hpo_ids": ["HP:0000004"], "excluded_hpo_ids": []}
        with native.session(self.engine, self.snapshot) as model:
            before, _ = native.run(patient, self.snapshot, model)
            after, diagnostics = native.run({**patient, "excluded_hpo_ids": ["HP:0000002"]}, self.snapshot, model)
        self.assertEqual(before, after)
        self.assertEqual(diagnostics["phenotype_input"]["negative_terms_not_used"], ["HP:0000002"])

    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()
        resources = files.read_json(Path(__file__).with_name("resources.json"))
        archive = Path(os.environ["PHRANK_TEST_ARCHIVE"])
        self.assertEqual(files.digest(archive), resources["engine"]["sha256"])
        owned_archive = self.root / archive.name
        shutil.copyfile(archive, owned_archive)

        with patch("phrank.engine.acquisition.obtain", return_value=owned_archive):
            self.engine = engine.initialize(date(2026, 10, 23), self.root, resources)

        obo, table = self.root / "hp.obo", self.root / "genes_to_phenotype.txt"
        obo.write_text(OBO)
        table.write_text("ncbi_gene_id\tgene_symbol\thpo_id\thpo_name\tfrequency\tdisease_id\n"
                         "11\tA\tHP:0000002\tfirst\t-\tOMIM:1\n"
                         "22\tB\tHP:0000003\tsecond\t-\tOMIM:2\n"
                         "33\tC\tHP:0000004\tintersection\t-\tOMIM:3\n")
        self.snapshot = dataset_normalization.normalize({"id": "fixture", "release": "v2024-07-01"},
                                                        {"hp.obo": obo, "genes_to_phenotype.txt": table}, self.root / "normalized")

    def test_exact_native_scores_and_independent_validation(self):
        patient = {"excluded_hpo_ids": [], "hpo_ids": ["HP:0000004", "HP:9999999"]}

        with native.session(self.engine, self.snapshot) as model:
            candidates, diagnostics = native.run(patient, self.snapshot, model)
            inspection, reference = dataset_inspection.inspect(self.snapshot, model)
            report = dataset_inspection.scores(set(patient["hpo_ids"]), candidates, reference)

        values = {row["id"]: row["score"] for row in candidates}
        self.assertAlmostEqual(values["33"], 2 * math.log2(1.5) + math.log2(3))
        self.assertAlmostEqual(values["11"], math.log2(1.5))
        self.assertEqual(ranking.rank(candidates, {"entrez_id": "11"}), (2, 3))
        self.assertEqual(ranking.rank(candidates, {"entrez_id": "44"}), (None, 3))
        self.assertEqual(diagnostics["unavailable_hpo_ids"], ["HP:9999999"])
        self.assertEqual(inspection["status"], "passed")
        self.assertEqual(report["candidate_scores_checked"], 3)
        self.assertFalse(any(name.startswith(engine.PACKAGE) for name in sys.modules))

    def test_truth_and_symbols_cannot_change_native_candidates(self):
        patient = {"excluded_hpo_ids": [], "hpo_ids": ["HP:0000092"], "truth": {"entrez_id": "999"}}

        with native.session(self.engine, self.snapshot) as model:
            candidates, diagnostics = native.run(patient, self.snapshot, model)

        self.assertEqual({row["id"] for row in candidates}, {"11", "22", "33"})
        self.assertEqual(diagnostics["mapped_hpo_ids"], {"HP:0000092": "HP:0000002"})
        self.assertEqual(ranking.rank(candidates, {"entrez_id": "999"}), (None, 3))

    def test_engine_reuse_and_modified_source_detection(self):
        resources = files.read_json(Path(__file__).with_name("resources.json"))

        with patch("phrank.engine.acquisition.obtain", side_effect=AssertionError("must reuse")):
            second = engine.initialize(date(2026, 10, 23), self.root, resources)

        self.assertEqual(second, self.engine)
        (self.engine.package / "utils.py").write_text("changed")

        with self.assertRaisesRegex(ValueError, "frozen source"):
            engine.initialize(date(2026, 10, 23), self.root, resources)

    def test_import_namespace_released_on_failure(self):
        with self.assertRaises(KeyboardInterrupt):
            with engine.load(self.engine):
                raise KeyboardInterrupt()

        self.assertFalse(any(name.startswith(engine.PACKAGE) for name in sys.modules))

    def test_routine_measurement_skips_software_inspection_and_releases_normalized_files(self):
        patient = {"patient_id": "fixture", "assembly": "hg38", "exclusion": "", "diseases": [],
                   "excluded_hpo_ids": [], "hpo_ids": ["HP:0000002"], "truth": {"entrez_id": "11"},
                   "novelty": classify({"diseases": []}, {}),
                   "publication": {"date": "2024-07-05", "lower": "2024-07-05", "upper": "2024-07-05"}}
        interval = {"id": "hpo_2024-07-01", "release": "v2024-07-01", "assembly": "hg38", "start_inclusive": "2024-07-01",
                    "resources": {name: {"name": name, "url": "https://example.org/" + name}
                                  for name in ("hp.obo", "genes_to_phenotype.txt")}}
        manifest = self.root / "fixture.json"
        files.write_json(manifest, {"fixture": True})
        datasets = Datasets(self.root / "datasets", manifest, (interval,))
        resources = {"common": SimpleNamespace(patients=SimpleNamespace(manifest=manifest)),
                     "engine": self.engine, "datasets": datasets}
        settings = {"study_date": date(2026, 10, 23), "analysis": {"deep_inspection": False}}
        scratch = self.root / "scratch"
        scratch.mkdir()

        with patch("phrank.measurement.catalogue.read", return_value=[patient]), \
                patch("phrank.dataset_processing.tempfile.gettempdir", return_value=str(scratch)), \
                patch("phrank.acquisition.obtain", side_effect=lambda resource, _: self.root / resource["name"]), \
                patch.object(dataset_inspection, "inspect", side_effect=AssertionError("routine inspection")), \
                patch.object(dataset_inspection, "scores", side_effect=AssertionError("routine score validation")):
            results = measurement.run(resources, settings, self.root / "results")

        with closing(sqlite3.connect(results.database)) as connection:
            position, diagnostic = connection.execute("SELECT correct_gene_rank, diagnostics FROM results").fetchone()
            status = json.loads(connection.execute("SELECT status FROM datasets").fetchone()[0])

        self.assertEqual(position, 1)
        self.assertEqual(json.loads(diagnostic)["score_validation"]["status"], "not_run")
        self.assertEqual(status["inspection"]["status"], "not_run")
        self.assertTrue(status["temporary_data_removed"])
        self.assertFalse(datasets.directory.exists())
        self.assertEqual(list(scratch.iterdir()), [])

    def test_parentless_term_is_scored_without_an_invented_edge(self):
        obo, table = self.root / "hp.obo", self.root / "genes_to_phenotype.txt"
        obo.write_text(OBO + "\n[Term]\nid: HP:0009094\nname: Cleft lower alveolar ridge\n")

        with table.open("a") as stream:
            stream.write("44\tD\tHP:0009094\tcleft\t-\tOMIM:4\n")

        snapshot = dataset_normalization.normalize({"id": "isolated", "release": "v2024-07-01"},
                                                    {"hp.obo": obo, "genes_to_phenotype.txt": table}, self.root / "isolated")

        with native.session(self.engine, snapshot) as model:
            candidates, _ = native.run({"excluded_hpo_ids": [], "hpo_ids": ["HP:0009094"]}, snapshot, model)
            _, reference = dataset_inspection.inspect(snapshot, model)
            dataset_inspection.scores({"HP:0009094"}, candidates, reference)

        self.assertEqual(snapshot.ontology.parents["HP:0009094"], ())
        self.assertEqual(snapshot.provenance["ontology"]["additional_roots"], ["HP:0009094"])
        self.assertEqual(ranking.rank(candidates, {"entrez_id": "44"}), (1, 4))
        self.assertGreater(next(row["score"] for row in candidates if row["id"] == "44"), 0)


if __name__ == "__main__":
    unittest.main()
