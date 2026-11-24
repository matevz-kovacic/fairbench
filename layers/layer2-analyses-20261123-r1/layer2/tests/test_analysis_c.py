"""Unit tests of layer 2, Analysis C.

Header lines are the providers' real ones; every data row is synthetic, so the
layer ships no provider data. Run in an image built from the temporal run's
source (run-layer2.sh tests). Tests of the temporal run's own classifiers are
skipped in an image that does not hold that classifier.
"""
import json
import sys
import tempfile
import unittest
from collections import defaultdict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import pandas as pd

import analysis_c as layer
import fresh_analysis as main

FORMAT_LINE = ("#Format: entrez-gene-id<tab>entrez-gene-symbol<tab>HPO-Term-ID<tab>HPO-Term-Name<tab>Frequency-Raw<tab>Frequency-HPO"
               "<tab>Additional Info from G-D source<tab>G-D source<tab>disease-ID for link\n")
HPOA_MODERN = "database_id\tdisease_name\tqualifier\thpo_id\treference\tevidence\tonset\tfrequency\tsex\tmodifier\taspect\tbiocuration\n"
HPOA_LEGACY = "#DatabaseID\tDiseaseName\tQualifier\tHPO_ID\tReference\tEvidence\tOnset\tFrequency\tSex\tModifier\tAspect\tBiocuration\n"


def write(path, text):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8", newline="\n")
    return path


def importable(name):
    try:
        __import__(name)
        return True
    except Exception:
        return False


class GeneFiles(unittest.TestCase):
    def setUp(self):
        self.folder = Path(tempfile.mkdtemp(prefix="layer2-test-"))

    def test_three_published_layouts_give_the_same_identifiers(self):
        nine = write(self.folder / "nine.txt", FORMAT_LINE + "900001\tGENEA\tHP:0000001\tTerm\t-\tHP:0040283\t-\tmim2gene\tOMIM:900001\n"
                     "900002\tGENEB\tHP:0000002\tTerm\t-\t\t-\tmim2gene\tOMIM:900002\n")
        four = write(self.folder / "four.txt", "ncbi_gene_id\tgene_symbol\thpo_id\thpo_name\n900001\tGENEA\tHP:0000001\tTerm\n900002\tGENEB\tHP:0000002\tTerm\n")
        six = write(self.folder / "six.txt", "ncbi_gene_id\tgene_symbol\thpo_id\thpo_name\tfrequency\tdisease_id\n"
                    "900001\tGENEA\tHP:0000001\tTerm\t-\tOMIM:900001\n900002\tGENEB\tHP:0000002\tTerm\t-\tOMIM:900002\n")
        results = [layer.gene_file(path) for path in (nine, four, six)]
        for identifiers, by_symbol, _ in results:
            self.assertEqual(identifiers, {"900001", "900002"})
            self.assertEqual(by_symbol["GENEA"], {"900001"})
        self.assertEqual([layout for _, _, layout in results], ["format_line_nine_columns", "named_4_columns", "named_6_columns"])

    def test_a_gene_absent_from_the_file_is_absent(self):
        path = write(self.folder / "g.txt", "ncbi_gene_id\tgene_symbol\thpo_id\thpo_name\n900001\tGENEA\tHP:0000001\tTerm\n")
        identifiers, by_symbol, _ = layer.gene_file(path)
        self.assertNotIn("900009", identifiers)
        self.assertFalse(by_symbol.get("GENEZ"))

    def test_another_header_stops(self):
        path = write(self.folder / "g.txt", "gene\tsymbol\tterm\n900001\tGENEA\tHP:0000001\n")
        with self.assertRaises(ValueError):
            layer.gene_file(path)

    def test_a_row_with_another_column_count_stops(self):
        path = write(self.folder / "g.txt", "ncbi_gene_id\tgene_symbol\thpo_id\thpo_name\n900001\tGENEA\tHP:0000001\n")
        with self.assertRaises(ValueError):
            layer.gene_file(path)

    def test_a_gene_identifier_that_is_not_a_number_stops(self):
        path = write(self.folder / "g.txt", "ncbi_gene_id\tgene_symbol\thpo_id\thpo_name\nGENEA\tGENEA\tHP:0000001\tTerm\n")
        with self.assertRaises(ValueError):
            layer.gene_file(path)


class LiricalSnapshots(unittest.TestCase):
    def folder(self, header):
        folder = Path(tempfile.mkdtemp(prefix="layer2-test-"))
        rows = ("OMIM:900001\tDisease one\t\tHP:0000001\tPMID:1\tPCS\t\t\t\t\tP\tcurator\n"
                "OMIM:900002\tDisease two\tNOT\tHP:0000002\tPMID:2\tPCS\t\t\t\t\tP\tcurator\n"
                "ORPHA:900003\tDisease three\t\tHP:0000003\tPMID:3\tPCS\t\t\t\t\tI\tcurator\n")
        write(folder / "phenotype.hpoa", "#description: synthetic\n" + header + rows)
        write(folder / "genes_to_disease.txt", "ncbi_gene_id\tgene_symbol\tassociation_type\tdisease_id\tsource\n"
              "NCBIGene:900001\tGENEA\tMENDELIAN\tOMIM:900001\tsynthetic\n"
              "NCBIGene:900002\tGENEB\tMENDELIAN\tOMIM:900002\tsynthetic\n"
              "NCBIGene:900003\tGENEC\tUNKNOWN\tORPHA:900003\tsynthetic\n")
        return folder

    def test_positive_rows_of_any_linked_disease_count_and_negated_rows_do_not(self):
        for header in (HPOA_MODERN, HPOA_LEGACY):
            linked, positive = layer.lirical_snapshot(self.folder(header))
            self.assertEqual(positive, {"OMIM:900001", "ORPHA:900003"})
            self.assertTrue(linked["900001"] & positive)
            self.assertFalse(linked["900002"] & positive)      # linked, but only a negated row
            self.assertTrue(linked["900003"] & positive)       # an Orphanet link counts on the snapshot
            self.assertFalse(linked.get("900009", set()))      # a gene without a link

    def test_an_unrecognized_link_file_stops(self):
        folder = self.folder(HPOA_MODERN)
        write(folder / "genes_to_disease.txt", "gene\tdisease\n900001\tOMIM:900001\n")
        with self.assertRaises(ValueError):
            layer.lirical_snapshot(folder)


class ExomiserSnapshots(unittest.TestCase):
    def folder(self):
        folder = Path(tempfile.mkdtemp(prefix="layer2-test-"))
        write(folder / "DISEASE.tsv", "DISEASE_ID\tOMIM_GENE_ID\tDISEASENAME\tGENE_ID\tTYPE\tINHERITANCE\n"
              "OMIM:900001\tOMIM:800001\tDisease one\t900001\tD\tR\n"
              "ORPHA:900002\t\\N\tDisease two\t900002\tD\tU\n"
              "OMIM:900003\t\\N\tDisease three\t\\N\tD\tU\n")
        write(folder / "DISEASE_HP.tsv", "DISEASE_ID\tHP_ID\nOMIM:900001\tHP:0000001,HP:0000002\nORPHA:900002\t\\N\nOMIM:900003\tHP:0000003\n")
        write(folder / "ENTREZ2SYM.tsv", "ENTREZID\tSYMBOL\n900001\tGENEA\n")
        outputs = {name: {"sha256": main.sha(folder / name)} for name in ("DISEASE.tsv", "DISEASE_HP.tsv", "ENTREZ2SYM.tsv")}
        write(folder / "export.json", json.dumps({"status": "passed", "outputs": outputs}))
        return folder

    def test_a_linked_disease_needs_terms(self):
        linked, with_terms = layer.exomiser_snapshot(self.folder())
        self.assertEqual(with_terms, {"OMIM:900001", "OMIM:900003"})
        self.assertTrue(linked["900001"] & with_terms)
        self.assertFalse(linked["900002"] & with_terms)        # linked, but the disease has no terms
        self.assertNotIn("\\N", linked)                         # a disease without a gene links nothing

    def test_a_changed_table_stops(self):
        folder = self.folder()
        with (folder / "DISEASE_HP.tsv").open("a", encoding="utf-8", newline="\n") as stream:
            stream.write("ORPHA:900002\tHP:0000009\n")
        with self.assertRaises(ValueError):
            layer.exomiser_snapshot(folder)

    def test_an_export_that_did_not_pass_stops(self):
        folder = self.folder()
        record = json.loads((folder / "export.json").read_text())
        write(folder / "export.json", json.dumps(dict(record, status="failed")))
        with self.assertRaises(ValueError):
            layer.exomiser_snapshot(folder)


class ExomiserClass(unittest.TestCase):
    a, b, c = ("OMIM:1", "HP:1"), ("OMIM:1", "HP:2"), ("OMIM:1", "HP:3")

    def test_an_empty_set_is_never_all_exclusive(self):
        self.assertEqual(layer.exomiser_class(set(), set(), set()), "no_association_final")
        # A profile without any phenotype-aspect pair: the empty set of such pairs is not "all exclusive".
        self.assertEqual(layer.exomiser_class({self.a}, set(), set()), "no_exclusive_support")

    def test_the_four_classes(self):
        self.assertEqual(layer.exomiser_class({self.a, self.b}, {self.a, self.b}, set()), "no_exclusive_support")
        self.assertEqual(layer.exomiser_class({self.a, self.b}, {self.a, self.b}, {self.a}), "some_exclusive")
        self.assertEqual(layer.exomiser_class({self.a, self.b}, {self.a, self.b}, {self.a, self.b}), "all_exclusive")
        # Pairs of another aspect (inheritance, onset) are outside the denominator.
        self.assertEqual(layer.exomiser_class({self.a, self.b, self.c}, {self.a}, {self.a}), "all_exclusive")

    def test_inconsistent_pairs_stop(self):
        with self.assertRaises(ValueError):
            layer.exomiser_class({self.a}, {self.a}, {self.b})


class Tables(unittest.TestCase):
    def cases(self):
        rows = []
        for index, (snapshot, tool, label, before, after) in enumerate([
                (False, False, "all_exclusive", 0.0, 1.0), (False, False, "some_exclusive", 0.0, 0.5),
                (True, False, "some_exclusive", 0.0, 1.0), (True, True, "no_exclusive_support", 1.0, 1.0),
                (True, True, "no_exclusive_support", 0.5, 0.0), (False, False, "no_association_final", 0.0, 0.0)]):
            rows.append(dict(system="synthetic", patient_id="P%d" % index, publication="PMID:%d" % (index % 3 + 1), snapshot_annotated=snapshot,
                             tool_visible_annotated=tool, final_class=label, baseline_top1=before, final_top1=after))
        return pd.DataFrame(rows)

    def test_cells_recombine_to_the_margins(self):
        counts, checks = layer.tabulate(self.cases(), "synthetic")
        self.assertEqual(len(counts), 2 * 2 * 4)
        cell = {(row["baseline_definition"], row["baseline_status"], row["final_class"]): row["patients"] for row in counts}
        self.assertEqual(cell[("snapshot", "unannotated_at_baseline", "all_exclusive")], 1)
        self.assertEqual(cell[("snapshot", "annotated_at_baseline", "some_exclusive")], 1)
        self.assertEqual(cell[("tool_visible", "unannotated_at_baseline", "some_exclusive")], 2)
        for definition in layer.DEFINITIONS:
            self.assertEqual(sum(value for key, value in cell.items() if key[0] == definition), 6)
        self.assertEqual(set(checks), set(layer.DEFINITIONS))

    def test_a_label_outside_the_four_classes_stops(self):
        cases = self.cases()
        cases.loc[0, "final_class"] = "something_else"
        with self.assertRaises(ValueError):
            layer.tabulate(cases, "synthetic")

    def test_contributions_recombine_in_the_observed_data(self):
        cases = self.cases()
        rows, draws = layer.account(cases, "final_class", "synthetic")
        self.assertEqual(sum(row["patients"] for row in rows), 6)
        total = 100 * (cases.final_top1.sum() - cases.baseline_top1.sum()) / 6
        self.assertAlmostEqual(sum(row["temporal_contribution_pp"] for row in rows), total, places=9)
        self.assertEqual(len(draws), 64)


class Labels(unittest.TestCase):
    def test_every_label_of_the_run_maps_to_one_of_the_four_classes(self):
        run_labels = {"all_exclusive", "some_exclusive", "none_exclusive", "gene_absent",          # source audit (Phrank, Phen2Disease)
                      "none_exclusive_recorded", "no_mapped_disease", "no_phenotype_assertions"}    # LIRICAL component record
        self.assertEqual(set(layer.FINAL_LABEL), run_labels)
        self.assertEqual(set(layer.FINAL_LABEL.values()), set(layer.CLASSES))
        for absent in ("gene_absent", "no_mapped_disease", "no_phenotype_assertions"):
            self.assertEqual(layer.FINAL_LABEL[absent], "no_association_final")
        with self.assertRaises(KeyError):
            layer.FINAL_LABEL["unknown_label"]

    def test_gene_identifiers(self):
        self.assertEqual(layer.gene_id("868"), "868")
        self.assertEqual(layer.gene_id(868.0), "868")
        with self.assertRaises(ValueError):
            layer.gene_id("CBLB")


class RunClassifiers(unittest.TestCase):
    """The temporal run's own classifiers: an empty association set is never "all exclusive"; a failed outcome is not zero credit."""

    def test_source_audit_of_phrank_and_phen2disease(self):
        from source_audit import provenance
        self.assertEqual(provenance.category(0, 0), "gene_absent")
        self.assertEqual(provenance.category(2, 2), "all_exclusive")
        self.assertEqual(provenance.category(2, 1), "some_exclusive")
        self.assertEqual(provenance.category(2, 0), "none_exclusive")
        with self.assertRaises(ValueError):
            provenance.category(1, 2)

    def test_source_audit_refuses_a_failed_outcome(self):
        from source_audit import provenance
        pair = pd.DataFrame([dict(patient_id="P1", outcome_baseline="failed", outcome_latest="ranked", top1_credit_baseline=0.0,
                                  top1_credit_latest=1.0, dataset_date_latest="2026-09-03", entrez_id=900001, publication_cluster="PMID:1")])
        gene = pd.DataFrame([dict(ncbi_gene_id="900001", owner="KEEP")])
        with self.assertRaises(ValueError):
            provenance.classify(pair, gene)
        pair.loc[0, "outcome_baseline"] = "not_ranked"          # a valid evaluation with zero credit is accepted
        self.assertEqual(provenance.classify(pair, gene).category.iloc[0], "none_exclusive")

    @unittest.skipUnless(importable("exomiser_components"), "this image does not hold the Exomiser component program")
    def test_exomiser_component_classifier(self):
        import exomiser_components
        frame = pd.DataFrame([dict(patient_id="P1", dataset_id="state", top1_credit=1.0,
                                   diagnostics=json.dumps({"expected_gene": {"entrez_id": "900001"}}))])
        pairs = pd.DataFrame([dict(patient_id="P1", publication_cluster="PMID:1", top1_credit_baseline=0.0)])
        cases, _ = exomiser_components.classify(frame, pairs, defaultdict(set), defaultdict(set), defaultdict(set), resolved=True)
        self.assertEqual(cases.support_group.iloc[0], "no_human_profile")
        self.assertEqual(int(cases.native_profile_pairs.iloc[0]), 0)

    @unittest.skipUnless(importable("lirical_components"), "this image does not hold the LIRICAL component program")
    def test_lirical_component_classifier(self):
        import lirical_components
        diagnostics = json.dumps({"expected_gene": {"entrez_id": "900001"}, "native_inputs": {"observedPhenotypicFeatures": [], "excludedPhenotypicFeatures": []}})
        frame = pd.DataFrame([dict(patient_id="P1", dataset_id="state", top1_credit=1.0, diagnostics=diagnostics)])
        pairs = pd.DataFrame([dict(patient_id="P1", publication_cluster="PMID:1", top1_credit_baseline=0.0, dataset_id_baseline="state")])
        cases, _, _ = lirical_components.prepare_queries(frame, pairs, defaultdict(set), defaultdict(set), defaultdict(set), set())
        self.assertEqual(cases.category.iloc[0], "no_mapped_disease")
        mapping = defaultdict(set, {"900001": {"OMIM:900001"}})
        cases, _, _ = lirical_components.prepare_queries(frame, pairs, mapping, defaultdict(set), defaultdict(set), set())
        self.assertEqual(cases.category.iloc[0], "no_phenotype_assertions")


if __name__ == "__main__":
    unittest.main()
