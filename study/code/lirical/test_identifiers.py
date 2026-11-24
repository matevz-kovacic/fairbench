"""HGNC format adaptation preserves named values and publishes only complete files."""

import tempfile
import unittest
from pathlib import Path

from .dataset_normalization import identifiers


class IdentifierTests(unittest.TestCase):
    def test_only_documented_merges_use_the_canonical_ncbi_symbol(self):
        rows = [{"hgnc_id": "HGNC:55559", "symbol": "SLC41A3-AS1", "entrez_id": "100874204"},
                {"hgnc_id": "HGNC:40244", "symbol": "ALDH1L1-AS1", "entrez_id": "100874204"}]
        converted, evidence = identifiers._resolve(rows)
        self.assertEqual(converted, [rows[1]])
        self.assertEqual({row["entrez_id"] for row in converted}, {row["entrez_id"] for row in rows})
        self.assertEqual(evidence[0]["canonical_symbol"], "ALDH1L1-AS1")
        self.assertEqual(evidence[0]["source"], "https://www.ncbi.nlm.nih.gov/gene/100874204")

        rows[0]["symbol"] = "UNRECOGNIZED"

        with self.assertRaisesRegex(ValueError, "requires source evidence"):
            identifiers._resolve(rows)

    def test_historical_and_current_layouts_preserve_every_value(self):
        for sortable in (False, True):
            with self.subTest(sortable=sortable), tempfile.TemporaryDirectory() as temporary:
                root = Path(temporary)
                source, target = root / "source.tsv", root / "native.tsv"
                header = [name for name in identifiers.COLUMNS if sortable or name != "location_sortable"]
                header += ["ensembl_gene_id", "extra_column"]
                rows = []

                for hgnc, symbol, entrez in (("HGNC:1", "GENE1", "123"), ("HGNC:2", "GENE2", "")):
                    row = {name: "" for name in header}
                    row.update(hgnc_id=hgnc, symbol=symbol, entrez_id=entrez, ensembl_gene_id="ENSG0001", extra_column='"unchanged"')
                    rows.append(row)

                source.write_text("\t".join(header) + "\n" + "".join("\t".join(row[name] for name in header) + "\n" for row in rows))
                report = identifiers.convert(source, target)
                lines = [line.split("\t") for line in target.read_text().splitlines()]
                self.assertEqual(lines[0][18], "entrez_id")
                self.assertEqual([line[18] for line in lines[1:]], ["123", ""])
                self.assertEqual(report["rows"], 2)
                self.assertEqual(report["rows_with_entrez"], 1)

                for original, values in zip(rows, lines[1:]):
                    converted = dict(zip(lines[0], values))
                    self.assertEqual({name: converted[name] for name in header}, original)

    def test_invalid_identifier_preserves_destination_and_removes_temporary(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            source, target = root / "source.tsv", root / "native.tsv"
            source.write_text("hgnc_id\tsymbol\tentrez_id\nHGNC:1\tGENE\tENSG0001\n")
            target.write_text("previous")

            with self.assertRaisesRegex(ValueError, "Malformed HGNC"):
                identifiers.convert(source, target)

            self.assertEqual(target.read_text(), "previous")
            self.assertFalse(target.with_name("native.tsv.tmp").exists())
