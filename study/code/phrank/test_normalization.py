"""Regression cases for namespace, historical formats, graph safety and cleanup."""

import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from phrank import dataset_normalization, dataset_processing, operations
from phrank.dataset_normalization import annotations
from common.hpo import ontology


OBO = """format-version: 1.2
data-version: hp/releases/2024-07-01

[Term]
id: HP:0000001
name: root

[Term]
id: HP:0000002
name: first
is_a: HP:0000001 ! root
alt_id: HP:0000092

[Term]
id: HP:0000003
name: second
is_a: HP:0000001 ! root

[Term]
id: HP:0000004
name: intersection
is_a: HP:0000002 ! first
is_a: HP:0000003 ! second

[Term]
id: HP:0000093
is_obsolete: true
replaced_by: HP:0000003

[Term]
id: HP:0000094
is_obsolete: true
"""


class NormalizationTest(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()
        self.obo = self.root / "hp.obo"
        self.obo.write_text(OBO, encoding="utf-8")
        self.table = self.root / "genes_to_phenotype.txt"
        self.interval = {"id": "hpo_2024-07-01", "release": "v2024-07-01", "resources": {}}
        self.acquired = {"hp.obo": self.obo, "genes_to_phenotype.txt": self.table}

    def modern(self, rows):
        self.table.write_text("\t".join(annotations.MODERN) + "\n" + "\n".join(rows) + "\n", encoding="utf-8")

    def test_reordered_header_uses_names_and_entrez_not_symbol(self):
        self.table.write_text("gene_symbol\thpo_name\tncbi_gene_id\thpo_id\tdisease_id\tfrequency\n"
                              "SAME\tfirst\t11\tHP:0000092\tOMIM:1\t-\n"
                              "SAME\tsecond\t22\tHP:0000093\tOMIM:2\t-\n")
        snapshot = dataset_normalization.normalize(self.interval, self.acquired, self.root / "native")
        self.assertEqual(snapshot.annotations.read_text(), "HP:0000002\t11\nHP:0000003\t22\n")
        self.assertEqual(set(snapshot.genes), {"11", "22"})
        self.assertIn("HP:0000004\tHP:0000002", snapshot.dag.read_text())
        self.assertIn("HP:0000004\tHP:0000003", snapshot.dag.read_text())
        dataset_normalization.release(snapshot)
        self.assertEqual(list(snapshot.directory.iterdir()), [])

    def test_legacy_duplicates_and_unresolved_obsolete_have_explicit_accounting(self):
        self.table.write_text("#Format: " + "<tab>".join(annotations.LEGACY) + "\n"
                              "11\tA\tHP:0000002\tfirst\t-\t\t-\tmim2gene\tOMIM:1\n"
                              "11\tA\tHP:0000002\tfirst\t-\t\t-\tmim2gene\tOMIM:2\n"
                              "11\tA\tHP:0000094\told\t-\t\t-\tmim2gene\tOMIM:2\n")
        pairs, genes, report = annotations.read(self.table, ontology.read(self.obo))
        self.assertEqual(pairs, {("HP:0000002", "11")})
        self.assertEqual(report["duplicate_pairs_collapsed"], 1)
        self.assertEqual(report["omitted_unresolved_rows"], 1)

    def test_invalid_namespace_or_unknown_term_fails_before_publication(self):
        for gene, term in (("ENSG00000000001", "HP:0000002"), ("HGNC:11", "HP:0000002"),
                           ("0011", "HP:0000002"), ("11", "HP:9999999")):
            with self.subTest(gene=gene, term=term):
                self.modern([gene + "\tA\t" + term + "\tfirst\t-\tOMIM:1"])

                with self.assertRaises(ValueError):
                    dataset_normalization.normalize(self.interval, self.acquired, self.root / "native")

                self.assertFalse((self.root / "native/phenotype-gene.tsv").exists())

    def test_unknown_legacy_header_is_not_guessed(self):
        self.table.write_text("#Format: something<tab>different\n11\tHP:0000002\n")

        with self.assertRaisesRegex(ValueError, "header"):
            annotations.read(self.table, ontology.read(self.obo))

    def test_april_2023_four_column_release(self):
        self.table.write_text("ncbi_gene_id\tgene_symbol\thpo_id\thpo_name\n11\tA\tHP:0000002\tfirst\n")
        pairs, genes, report = annotations.read(self.table, ontology.read(self.obo))
        self.assertEqual(pairs, {("HP:0000002", "11")})
        self.assertEqual(report["layout"], "named_four_columns")

    def test_obsolete_stanza_and_matching_alternate_id_resolve_consistently(self):
        self.obo.write_text(OBO.replace("name: second", "name: second\nalt_id: HP:0000093"))
        self.assertEqual(ontology.read(self.obo).resolve("HP:0000093"), "HP:0000003")
        self.obo.write_text(OBO.replace("name: first", "name: first\nalt_id: HP:0000093"))

        graph = ontology.read(self.obo)
        self.assertIsNone(graph.resolve("HP:0000093"))
        self.assertEqual(graph.ambiguous["HP:0000093"], ["HP:0000002", "HP:0000003"])

    def test_cycle_missing_parent_and_alias_conflict_are_rejected(self):
        for text in (OBO.replace("is_a: HP:0000001 ! root", "is_a: HP:0000004 ! cycle", 1),
                     OBO.replace("is_a: HP:0000001 ! root", "is_a: HP:9999999 ! missing", 1),
                     OBO.replace("alt_id: HP:0000092", "alt_id: HP:0000003")):
            with self.subTest(text=text[:40]):
                self.obo.write_text(text)

                with self.assertRaises(ValueError):
                    ontology.read(self.obo)

    def test_snapshot_failure_and_interrupt_remove_owned_outputs(self):
        self.modern(["11\tA\tHP:0000002\tfirst\t-\tOMIM:1"])
        datasets = SimpleNamespace(directory=self.root / "datasets")
        interval = {**self.interval, "resources": {name: {"name": name} for name in self.acquired}}
        scratch = self.root / "scratch"
        scratch.mkdir()

        for failure in (ValueError("consumer failed"), KeyboardInterrupt()):
            def consume(snapshot):
                self.assertTrue(snapshot.annotations.exists())
                raise failure

            with patch("phrank.dataset_processing.acquisition.obtain", side_effect=lambda resource, _: self.acquired[resource["name"]]), \
                    patch("phrank.dataset_processing.tempfile.gettempdir", return_value=str(scratch)):
                with self.assertRaises(type(failure)):
                    dataset_processing.process(interval, datasets, consume)

            self.assertFalse(datasets.directory.exists())
            self.assertEqual(list(scratch.iterdir()), [])

    def test_atomic_second_output_failure_cleans_first_output(self):
        self.modern(["11\tA\tHP:0000002\tfirst\t-\tOMIM:1"])
        from common import files
        real = files.atomic_file

        def fail_second(path):
            if path.name == "phenotype-gene.tsv":
                raise OSError("disk full")

            return real(path)

        with patch.object(files, "atomic_file", side_effect=fail_second):
            with self.assertRaisesRegex(OSError, "disk full"):
                dataset_normalization.normalize(self.interval, self.acquired, self.root / "native")

        self.assertEqual(list((self.root / "native").iterdir()), [])

    def test_workspace_cleanup_preserves_primary_error(self):
        with patch("phrank.operations.files.remove_tree", side_effect=OSError("locked")):
            with self.assertRaisesRegex(ValueError, "primary") as raised:
                with operations.workspace(self.root, "work-"):
                    raise ValueError("primary")

        self.assertIn("locked", raised.exception.__notes__[0])


if __name__ == "__main__":
    unittest.main()
