"""Unit tests of layer 2, Analysis D. Synthetic records only."""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import analysis_d as layer


def record(priority, organisms, network, combined=0.5, variant=1.0):
    return {"priorityScore": priority, "variantScore": variant, "combinedScore": combined,
            "priorityResults": {"HIPHIVE_PRIORITY": {"ppiScore": network,
                                                     "phenotypeEvidence": [{"model": {"organism": organism}, "score": score} for organism, score in organisms]}}}


class PrintedPrecision(unittest.TestCase):
    def test_equal_to_four_printed_decimals(self):
        self.assertTrue(layer.printed_equal(0.5015516103012487, 0.5016))
        self.assertTrue(layer.printed_equal(0.3344926231566353, 0.3345))
        self.assertTrue(layer.printed_equal(0.0, 0.0))
        self.assertFalse(layer.printed_equal(0.5015516103012487, 0.5017))
        self.assertFalse(layer.printed_equal(0.50149, 0.5016))


class Alleles(unittest.TestCase):
    def test_the_deposit_variant_field(self):
        self.assertEqual(layer.alleles("19-797498-A-C:heterozygous"), {("19", 797498, "A", "C")})
        self.assertEqual(layer.alleles("chr1-100-A-T:heterozygous;1-200-G-GA:heterozygous"), {("1", 100, "A", "T"), ("1", 200, "G", "GA")})
        self.assertEqual(layer.alleles(""), set())
        # The deposit writes X; our variant audit numbers the chromosome 23. Both are one allele.
        self.assertEqual(layer.alleles("X-48688391-T-C:hemizygous"), {(layer.contig("23"), 48688391, "T", "C")})
        self.assertEqual([layer.contig(name) for name in ("chrX", "Y", "MT", "7")], ["23", "24", "25", "7"])

    def test_another_format_stops(self):
        with self.assertRaises(ValueError):
            layer.alleles("NM_000001.1:c.1A>T")


class OurScores(unittest.TestCase):
    def test_scores_by_channel(self):
        scores, records = layer.our_scores([record(0.5, [("MOUSE", 0.3), ("FISH", 0.2), ("MOUSE", 0.1)], 0.5)])
        self.assertEqual(records, 1)
        self.assertEqual((scores["phenotype"], scores["human"], scores["mouse"], scores["fish"], scores["network"]), (0.5, 0.0, 0.3, 0.2, 0.5))

    def test_records_of_one_gene_share_their_phenotype_scores(self):
        scores, records = layer.our_scores([record(0.5, [("HUMAN", 0.5)], 0.1, combined=0.2), record(0.5, [("HUMAN", 0.5)], 0.1, combined=0.7)])
        self.assertEqual((records, scores["combined"]), (2, 0.7))
        with self.assertRaises(ValueError):
            layer.our_scores([record(0.5, [("HUMAN", 0.5)], 0.1), record(0.6, [("HUMAN", 0.5)], 0.1)])

    def test_no_record_stops(self):
        with self.assertRaises(ValueError):
            layer.our_scores([])

    def test_phenotype_scores_by_mode_of_inheritance(self):
        held = record(0.79, [("HUMAN", 0.79)], 0.0)
        held["geneScores"] = [{"modeOfInheritance": "AUTOSOMAL_DOMINANT", "phenotypeScore": 0.276, "contributingVariants": []},
                              {"modeOfInheritance": "AUTOSOMAL_RECESSIVE", "phenotypeScore": 0.79, "contributingVariants": [{"start": 1}, {"start": 2}]},
                              {"modeOfInheritance": "X_RECESSIVE"}, {"modeOfInheritance": "ANY", "phenotypeScore": 0.5, "contributingVariants": [{"start": 1}]}]
        scores, _ = layer.our_scores([held])
        self.assertEqual(scores["by_mode"], {"AD": 0.276, "AR": 0.79, "XR": 0.0})
        # Compatible in this genome: only a mode with a contributing variant.
        self.assertEqual(scores["compatible"], {"AR"})

    def test_a_field_the_engine_left_out_is_zero_and_is_flagged(self):
        scores, _ = layer.our_scores([{"combinedScore": 0.001, "variantScore": 1.0, "priorityResults": {"HIPHIVE_PRIORITY": {"priorityType": "HIPHIVE_PRIORITY"}}}])
        self.assertEqual((scores["phenotype"], scores["human"], scores["network"], scores["phenotype_field_absent"]), (0.0, 0.0, 0.0, True))
        scores, _ = layer.our_scores([record(0.5, [("HUMAN", 0.5)], 0.1)])
        self.assertFalse(scores["phenotype_field_absent"])


class GenePlaces(unittest.TestCase):
    def test_a_gene_with_two_rows_counts_once(self):
        table = [{"#RANK": "1", "ENTREZ_GENE_ID": "10", "GENE_SYMBOL": "A"}, {"#RANK": "2", "ENTREZ_GENE_ID": "10", "GENE_SYMBOL": "A"},
                 {"#RANK": "3", "ENTREZ_GENE_ID": "20", "GENE_SYMBOL": "B"}, {"#RANK": "4", "ENTREZ_GENE_ID": "30", "GENE_SYMBOL": "C"},
                 {"#RANK": "5", "ENTREZ_GENE_ID": "20", "GENE_SYMBOL": "B"}]
        self.assertEqual(layer.gene_places(table), {("10", "A"): 1, ("20", "B"): 2, ("30", "C"): 3})

    def test_genes_without_an_identifier_stay_apart(self):
        table = [{"#RANK": "1", "ENTREZ_GENE_ID": "-1", "GENE_SYMBOL": "A"}, {"#RANK": "2", "ENTREZ_GENE_ID": "-1", "GENE_SYMBOL": "B"}]
        self.assertEqual(layer.gene_places(table), {("-1", "A"): 1, ("-1", "B"): 2})

    def test_a_table_out_of_order_stops(self):
        with self.assertRaises(ValueError):
            layer.gene_places([{"#RANK": "2", "ENTREZ_GENE_ID": "10", "GENE_SYMBOL": "A"}, {"#RANK": "1", "ENTREZ_GENE_ID": "20", "GENE_SYMBOL": "B"}])


class Within(unittest.TestCase):
    def test_a_gene_that_was_not_returned_is_never_among_the_first(self):
        row = dict(our_outcome="not_ranked", our_rank=None, deposit_returned=False, deposit_rank=None)
        self.assertFalse(layer.within(row, 10, "our"))
        self.assertFalse(layer.within(row, 10, "deposit"))

    def test_ranks(self):
        row = dict(our_outcome="ranked", our_rank=9, deposit_returned=True, deposit_rank=2)
        self.assertEqual((layer.within(row, 1, "our"), layer.within(row, 10, "our"), layer.within(row, 1, "deposit"), layer.within(row, 10, "deposit")),
                         (False, True, False, True))


if __name__ == "__main__":
    unittest.main()
