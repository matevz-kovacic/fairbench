"""Scientific novelty needs positive dated evidence, independent of snapshots."""

import unittest
import tempfile
from pathlib import Path

from common import files
from . import annotate, diseases
from .classification import classify
from .evidence import acquire, index
from . import dating
from .. import catalogue, diagnosis
from ..test_inputs import packet


def patient(identifier="case", pmid="20", date="2020-02-01", gene="HGNC:1", disease="OMIM:1"):
    return {"patient_id": identifier, "publication": {"pmid": pmid, "date": date, "lower": date, "upper": date},
            "truth": {"hgnc_id": gene}, "diseases": [{"id": disease, "label": "example"}], "source_sha256": "source"}


def discovery(subject, pmid="20", date="2020-02-01"):
    return {"subject": subject, "pmid": pmid, "date": date, "lower": date, "upper": date,
            "first_report": True, "source": "reviewed_first_report"}


def report(subject, pmid="10", date="2019-01-01", **extra):
    return {**discovery(subject, pmid, date), "first_report": False, **extra}


class NoveltyTests(unittest.TestCase):
    def classify(self, case, reports=(), reviewed=()):
        return classify(case, index([case, *reports], reviewed))

    def test_no_evidence_is_unresolved_not_new(self):
        self.assertEqual(self.classify(patient())["stratum"], "unresolved")

    def test_conflicting_prior_association_is_independent_of_disease_order(self):
        case = patient()
        case["diseases"].append({"id": "OMIM:2", "label": "other"})
        evidence = {("gene", "HGNC:1"): [discovery(["gene", "HGNC:1"])],
                    ("association", "HGNC:1", "OMIM:1"): [report(["association", "HGNC:1", "OMIM:1"])]}
        first = classify(case, evidence)
        case["diseases"].reverse()
        second = classify(case, evidence)
        self.assertEqual(first, second)
        self.assertEqual(first["gene_status"], "unresolved")
        self.assertEqual(first["association_status"], "unresolved")
        self.assertEqual(first["attribute_basis"]["associations"]["OMIM:2"], "unresolved")

    def test_unusable_patient_evidence_with_null_bounds_remains_unresolved(self):
        record = report(["gene", "HGNC:1"], source="published_patient", usable=False, lower=None, upper=None)
        result = classify(patient(), {("gene", "HGNC:1"): [record]})
        self.assertEqual(result["gene_status"], "unresolved")
        self.assertEqual(result["resolution"]["gene"], "prior_patient_annotation_requires_review")

    def test_reviewed_gene_discovery_keeps_precedence_over_the_cohort_proxy(self):
        case = patient()
        annotate([case], [discovery(["gene", "HGNC:1"])])
        result = case["novelty"]
        self.assertEqual(result["attribute_basis"]["associations"]["OMIM:1"], "curated_evidence")
        self.assertEqual(result["resolution"]["associations"]["OMIM:1"], "reviewed_first_human_disease_gene_report")

    def test_reviewed_prior_report_establishes_the_specific_association(self):
        result = self.classify(patient(), reviewed=[report(["association", "HGNC:1", "OMIM:1"]), report(["disease", "OMIM:1"])])
        self.assertEqual(result["stratum"], "known_association")
        self.assertEqual(result["disease_status"], "known")

    def test_retrospectively_annotated_patient_does_not_establish_historical_knowledge(self):
        result = self.classify(patient(), [patient("prior", "10", "1985-01-01")])
        self.assertEqual(result["stratum"], "unresolved")
        self.assertEqual(result["gene_status"], "unresolved")
        self.assertEqual(result["resolution"]["gene"], "prior_patient_annotation_requires_review")

    def test_known_gene_does_not_establish_a_different_association(self):
        result = self.classify(patient(), reviewed=[report(["gene", "HGNC:1"])])
        self.assertEqual(result["gene_status"], "known")
        self.assertEqual(result["association_status"], "unresolved")

    def test_new_pair_in_known_gene_requires_reviewed_first_report(self):
        result = self.classify(patient(), reviewed=[report(["gene", "HGNC:1"]), discovery(["association", "HGNC:1", "OMIM:1"])])
        self.assertEqual(result["stratum"], "new_association_known_gene")

    def test_new_gene_can_explain_previously_described_disease(self):
        result = self.classify(patient(), reviewed=[report(["disease", "OMIM:1"]), discovery(["gene", "HGNC:1"])])
        self.assertEqual(result["stratum"], "new_disease_gene")
        self.assertEqual(result["disease_status"], "known")

    def test_new_disease_requires_its_own_reviewed_evidence(self):
        result = self.classify(patient(), reviewed=[discovery(["gene", "HGNC:1"]), discovery(["disease", "OMIM:1"])])
        self.assertEqual(result["disease_status"], "new")

    def test_reviewed_gene_discovery_remains_identifiable_without_a_disease_id(self):
        case = patient()
        case["diseases"] = []
        result = self.classify(case, reviewed=[discovery(["gene", "HGNC:1"])])
        self.assertEqual(result["stratum"], "new_disease_gene")
        self.assertEqual(result["association_status"], "unresolved")

    def test_sibling_in_same_paper_cannot_establish_prior_knowledge(self):
        result = self.classify(patient(), [patient("sibling")])
        self.assertEqual(result["stratum"], "unresolved")

    def test_same_doi_or_explicit_republication_is_not_independent_prior_evidence(self):
        for key, first, second in (("doi", "10.123/paper", "10.123/paper"), ("same_work_pmids", ["10"], [])):
            case, prior = patient(), patient("prior", "10", "2019-01-01")
            case["publication"][key], prior["publication"][key] = first, second
            reviewed = report(["gene", "HGNC:1"], **{key: second})
            result = self.classify(case, reviewed=[reviewed])
            self.assertEqual(result["stratum"], "unresolved")
            self.assertEqual(result["resolution"]["gene"], "earlier_version_of_case_publication")

    def test_each_discovery_is_dated_from_its_own_publication(self):
        first = discovery(["gene", "HGNC:1"], "10", "1999-01-01")
        second = discovery(["gene", "HGNC:2"], "30", "1999-01-01")
        rows = {"10": {"pmid": "10", "status": "ok", "pubdate": "2019-05-01", "epubdate": "2019-04-02"},
                "30": {"pmid": "30", "status": "ok", "pubdate": "2021"}}
        verified = dating.resolve([first, second], rows)
        self.assertEqual([row["date"] for row in verified], ["2019-04-02", "2021"])
        self.assertEqual(verified[1]["upper"], "2021-12-31")
        self.assertEqual(verified[0]["asserted_date"], "1999-01-01")

    def test_undated_discovery_never_uses_the_asserted_date_as_a_fallback(self):
        records = dating.resolve([discovery(["gene", "HGNC:1"], "10", "1999-01-01")], {})
        result = self.classify(patient(), reviewed=records)
        self.assertEqual(result["gene_status"], "unresolved")
        self.assertEqual(result["resolution"]["gene"], "discovery_publication_date_unresolved")
        self.assertEqual(result["evidence"][0]["dating_issue"], "publication_date_missing")

    def test_gene_aliases_with_the_same_hgnc_identity_are_one_causal_gene(self):
        source = packet()
        genomic = source["interpretations"][0]["diagnosis"]["genomicInterpretations"]
        genomic.append({"interpretationStatus": "CAUSATIVE", "geneDescriptor": {"valueId": "HGNC:1", "symbol": "OLD_NAME"}})
        self.assertEqual(diagnosis.causal_gene(source), ("HGNC:1", "GENE;OLD_NAME"))
        genomic[-1]["geneDescriptor"]["valueId"] = "HGNC:2"

        with self.assertRaisesRegex(ValueError, "one_identified"):
            diagnosis.causal_gene(source)

    def test_siblings_do_not_multiply_the_same_publication_evidence(self):
        rows = [patient("first", "10", "2019-01-01"), patient("second", "10", "2019-01-01")]
        indexed = index(rows, [])
        self.assertEqual(len(indexed[("gene", "HGNC:1")]), 1)
        self.assertEqual(indexed, index(list(reversed(rows)), []))

    def test_same_day_different_paper_and_overlapping_bounds_are_unresolved(self):
        earlier = patient("other", "10")
        self.assertEqual(self.classify(patient(), [earlier])["stratum"], "unresolved")
        earlier["publication"].update(lower="2020-01-01", upper="2020-12-31")
        self.assertEqual(self.classify(patient(), [earlier])["stratum"], "unresolved")

    def test_first_report_uses_publication_identity_despite_partial_date(self):
        result = self.classify(patient(), reviewed=[discovery(["gene", "HGNC:1"], date="2020-02-28")])
        self.assertEqual(result["gene_status"], "new")

    def test_conflicting_audit_and_earlier_report_never_claim_new_gene(self):
        result = self.classify(patient(), reviewed=[report(["gene", "HGNC:1"]), discovery(["gene", "HGNC:1"])])
        self.assertEqual(result["gene_status"], "unresolved")

    def test_later_first_discovery_cannot_prove_case_was_novel(self):
        result = self.classify(patient(), reviewed=[discovery(["gene", "HGNC:1"], "30", "2021-01-01")])
        self.assertEqual(result["stratum"], "unresolved")

    def test_evidence_identity_is_deterministic(self):
        cases = [patient(), patient("prior", "10", "2019-01-01")]
        annotate(cases, {})
        expected = cases[0]["novelty"]
        annotate(list(reversed(cases)), {})
        self.assertEqual(cases[0]["novelty"], expected)

    def test_only_diagnoses_with_causative_interpretations_supply_disease_ids(self):
        packet = {"diseases": [{"term": {"id": "OMIM:wrong"}}], "interpretations": [
            {"diagnosis": {"disease": {"id": "OMIM:1", "label": "diagnosis"}, "genomicInterpretations": [
                {"interpretationStatus": "CAUSATIVE"}]}},
            {"diagnosis": {"disease": {"id": "OMIM:2"}, "genomicInterpretations": [
                {"interpretationStatus": "CANDIDATE"}]}}]}
        self.assertEqual(diseases(packet), [{"id": "OMIM:1", "label": "diagnosis"}])

    def test_earlier_report_can_supply_knowledge_even_when_its_variant_is_unsupported(self):
        source = packet()
        source.update(id="prior", metaData={"externalReferences": [{"id": "PMID:10"}]})
        diagnosis = source["interpretations"][0]["diagnosis"]
        diagnosis["disease"] = {"id": "OMIM:1"}
        del diagnosis["genomicInterpretations"][0]["variantInterpretation"]["variationDescriptor"]["vcfRecord"]
        identifiers = {"HGNC:1": {"status": "Approved", "symbol": "GENE", "entrez_id": "1", "ensembl_gene_id": "ENSG1"}}
        earlier = catalogue._patient(source, {"10": {"pmid": "10", "status": "ok", "pubdate": "2019-01-01"}}, identifiers)
        earlier["source_sha256"] = "source"
        self.assertEqual(earlier["exclusion"], "causal_variant_has_no_vcf_record")
        result = self.classify(patient(), [earlier])
        self.assertEqual(result["stratum"], "unresolved")
        self.assertEqual(result["resolution"]["gene"], "prior_patient_annotation_requires_review")

    def test_separate_system_code_freezes_reuse_identical_shared_evidence(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            first = root / "system_one" / "audit.tsv"
            second = root / "system_two" / "audit.tsv"
            first.parent.mkdir()
            second.parent.mkdir()
            first.write_text("same reviewed evidence", encoding="utf-8")
            second.write_bytes(first.read_bytes())
            initial = acquire({"gene_audit": files.identity(first)}, root / "data")
            repeated = acquire({"gene_audit": files.identity(second)}, root / "data")
            self.assertEqual(initial, repeated)

            Path(initial["gene_audit"]["path"]).write_text("changed", encoding="utf-8")

            with self.assertRaisesRegex(ValueError, "Shared novelty evidence changed"):
                acquire({"gene_audit": files.identity(first)}, root / "data")
