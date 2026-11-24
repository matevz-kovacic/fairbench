"""Historical formats, namespace integrity and exceptional cleanup boundaries."""

import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from common.hpo.gene_annotations import LEGACY
from phen2disease import dataset_normalization, dataset_processing


OBO = """format-version: 1.2
data-version: hp/releases/2024-07-01

[Term]
id: HP:0000001
name: All

[Term]
id: HP:0000118
name: Phenotypic abnormality
is_a: HP:0000001

[Term]
id: HP:0000005
name: Mode of inheritance
is_a: HP:0000001

[Term]
id: HP:0000006
name: Autosomal dominant
is_a: HP:0000005

[Term]
id: HP:0000002
name: first
is_a: HP:0000118
alt_id: HP:0000092

[Term]
id: HP:0000003
name: second
is_a: HP:0000118

[Term]
id: HP:0000004
name: specific first
is_a: HP:0000002

[Term]
id: HP:0000093
is_obsolete: true
replaced_by: HP:0000003
"""


class NormalizationTest(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()
        self.obo = self.root / "hp.obo"
        self.table = self.root / "genes_to_phenotype.txt"
        self.obo.write_text(OBO, encoding="utf-8")
        self.interval = {"id": "hpo_2024-07-01", "release": "v2024-07-01"}
        self.acquired = {"hp.obo": self.obo, "genes_to_phenotype.txt": self.table}

    def modern(self, rows):
        self.table.write_text("gene_symbol\thpo_name\tncbi_gene_id\thpo_id\tdisease_id\tfrequency\n"
                              + "\n".join(rows) + "\n", encoding="utf-8")

    def test_named_columns_preserve_distinct_gene_and_disease_namespaces(self):
        self.modern(["SAME\tfirst\t11\tHP:0000092\tOMIM:123456\t-",
                     "SAME\tsecond\t22\tHP:0000093\tORPHA:123456\t-",
                     "ALIAS\tfirst\t11\tHP:0000002\tOMIM:123456\t-"])
        snapshot = dataset_normalization.normalize(self.interval, self.acquired, self.root / "normalized")
        self.assertEqual(snapshot.diseases, {"OMIM:123456": ("HP:0000002",), "ORPHA:123456": ("HP:0000003",)})
        self.assertEqual(snapshot.disease_genes, {"OMIM:123456": ("11",), "ORPHA:123456": ("22",)})
        self.assertEqual(snapshot.genes["11"], ("ALIAS", "SAME"))
        dataset_normalization.release(snapshot)
        self.assertEqual(list(snapshot.directory.iterdir()), [])

    def test_legacy_rows_build_the_same_relationships(self):
        self.table.write_text("#Format: " + "<tab>".join(LEGACY) + "\n"
                              "11\tA\tHP:0000002\tfirst\t-\t\t-\tmim2gene\tOMIM:123456\n")
        snapshot = dataset_normalization.normalize(self.interval, self.acquired, self.root / "normalized")
        self.assertEqual(snapshot.disease_genes, {"OMIM:123456": ("11",)})

    def test_four_column_export_cannot_invent_disease_associations(self):
        self.table.write_text("ncbi_gene_id\tgene_symbol\thpo_id\thpo_name\n11\tA\tHP:0000002\tfirst\n")

        with self.assertRaisesRegex(ValueError, "disease identifiers"):
            dataset_normalization.normalize(self.interval, self.acquired, self.root / "normalized")

        self.assertEqual(list((self.root / "normalized").iterdir()), [])

    def test_invalid_identifiers_are_rejected(self):
        for gene, term, disease in (("HGNC:11", "HP:0000002", "OMIM:123456"),
                                    ("11", "HP:9999999", "OMIM:123456"), ("11", "HP:0000002", "123456")):
            self.modern(["A\tfirst\t" + gene + "\t" + term + "\t" + disease + "\t-"])

            with self.subTest(gene=gene, term=term, disease=disease), self.assertRaises(ValueError):
                dataset_normalization.normalize(self.interval, self.acquired, self.root / "normalized")

    def test_partial_normalization_output_is_removed(self):
        self.modern(["A\tfirst\t11\tHP:0000002\tOMIM:123456\t-"])
        write = dataset_normalization.files.write_json

        def fail_second(path, value):
            if path.name == "disease-genes.json":
                raise OSError("disk full")

            write(path, value)

        with patch.object(dataset_normalization.files, "write_json", side_effect=fail_second):
            with self.assertRaisesRegex(OSError, "disk full"):
                dataset_normalization.normalize(self.interval, self.acquired, self.root / "normalized")

        self.assertEqual(list((self.root / "normalized").iterdir()), [])

    def test_processing_cleans_after_consumer_failure_or_interrupt(self):
        self.modern(["A\tfirst\t11\tHP:0000002\tOMIM:123456\t-"])
        interval = {**self.interval, "resources": {name: {"name": name} for name in self.acquired}}
        datasets = SimpleNamespace(directory=self.root / "datasets")
        scratch = self.root / "scratch"
        scratch.mkdir()

        for error in (ValueError("failed score"), KeyboardInterrupt()):
            def consume(snapshot):
                self.assertTrue((snapshot.directory / "disease-genes.json").exists())
                raise error

            with patch("phen2disease.acquisition.obtain", side_effect=lambda resource, _: self.acquired[resource["name"]]), \
                    patch("phen2disease.dataset_processing.tempfile.gettempdir", return_value=str(scratch)):
                with self.assertRaises(type(error)):
                    dataset_processing.process(interval, datasets, consume)

            self.assertFalse(datasets.directory.exists())
            self.assertEqual(list(scratch.iterdir()), [])


if __name__ == "__main__":
    unittest.main()
