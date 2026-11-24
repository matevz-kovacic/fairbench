"""Cohort proxies remain explicit and never override stronger reviewed evidence."""

import unittest

from . import annotate
from .test_novelty import discovery, patient, report
from . import test_curations


class CohortTests(unittest.TestCase):
    def classify(self, case, prior=(), reviewed=()):
        rows = [case, *prior]
        annotate(rows, reviewed)

        return case["novelty"]

    def test_first_observed_gene_is_explicitly_a_proxy(self):
        result = self.classify(patient())
        self.assertEqual(result["stratum"], "new_disease_gene")
        self.assertEqual(result["basis"], "cohort_first_observed")
        self.assertEqual(result["attribute_basis"]["gene"], "cohort_first_observed")
        self.assertEqual(result["disease_status"], "unresolved")

    def test_first_pair_in_previously_observed_gene(self):
        earlier = patient("prior", "10", "2010-01-01", disease="OMIM:2")
        result = self.classify(patient(), [earlier])
        self.assertEqual(result["stratum"], "new_association_known_gene")
        self.assertEqual(result["basis"], "cohort_first_observed")
        self.assertEqual(result["gene_status"], "known")
        self.assertEqual(result["association_status"], "new")

    def test_previously_observed_pair_is_known_by_proxy(self):
        result = self.classify(patient(), [patient("prior", "10", "2010-01-01")])
        self.assertEqual(result["stratum"], "known_association")
        self.assertEqual(result["basis"], "cohort_first_observed")

    def test_measurement_exclusions_do_not_remove_historical_evidence(self):
        earlier = patient("prior", "10", "1985-01-01")
        earlier["exclusion"] = "causal_variant_has_no_vcf_record"
        result = self.classify(patient(), [earlier])
        self.assertEqual(result["stratum"], "known_association")

    def test_siblings_share_the_same_label_and_evidence(self):
        rows = [patient("second"), patient("first")]
        annotate(rows, [])
        self.assertEqual(rows[0]["novelty"], rows[1]["novelty"])
        self.assertEqual(rows[0]["novelty"]["gene_status"], "new")
        expected = rows[0]["novelty"]
        annotate(list(reversed(rows)), [])
        self.assertEqual(rows[0]["novelty"], expected)

    def test_same_day_or_overlapping_publications_cannot_establish_first(self):
        for lower, upper in (("2020-02-01", "2020-02-01"), ("2020-01-01", "2020-12-31")):
            earlier = patient("prior", "10", lower)
            earlier["publication"]["upper"] = upper
            result = self.classify(patient(), [earlier])
            self.assertEqual(result["stratum"], "unresolved")
            self.assertEqual(result["resolution"]["gene"], "overlapping_cohort_publication_dates")

    def test_later_reports_do_not_change_first_observed_status(self):
        result = self.classify(patient(), [patient("later", "30", "2021-01-01")])
        self.assertEqual(result["stratum"], "new_disease_gene")

    def test_republication_and_same_doi_do_not_become_independent_evidence(self):
        for kind in ("doi", "republication"):
            case, earlier = patient(), patient("prior", "10", "2019-01-01")

            if kind == "doi":
                case["publication"]["doi"] = earlier["publication"]["doi"] = "10.123/same"

            else:
                case["publication"]["same_work_pmids"] = ["10"]

            result = self.classify(case, [earlier])
            self.assertEqual(result["stratum"], "unresolved")
            self.assertEqual(result["resolution"]["gene"], "earlier_version_of_case_publication")

    def test_reviewed_first_gene_report_overrides_earlier_retrospective_annotations(self):
        earlier = patient("clinical_description", "10", "1985-01-01")
        result = self.classify(patient(), [earlier], [discovery(["gene", "HGNC:1"])])
        self.assertEqual(result["stratum"], "new_disease_gene")
        self.assertEqual(result["basis"], "curated_evidence")
        self.assertEqual(result["association_status"], "new")

    def test_known_gene_correction_blocks_pre_discovery_pair_observations(self):
        reviewed = [discovery(["gene", "HGNC:1"], "15", "2010-01-01")]
        old = patient("clinical_description", "10", "1985-01-01")
        result = self.classify(patient(), [old], reviewed)
        self.assertEqual(result["stratum"], "new_association_known_gene")
        self.assertEqual(result["attribute_basis"]["gene"], "curated_evidence")
        self.assertEqual(result["attribute_basis"]["associations"]["OMIM:1"], "cohort_first_observed")
        self.assertEqual(old["novelty"]["stratum"], "unresolved")
        self.assertEqual(old["novelty"]["association_status"], "unresolved")

    def test_unverified_reviewed_discovery_cannot_be_replaced_by_proxy(self):
        row = {**discovery(["gene", "HGNC:1"], "10", "1999-01-01"), "usable": False}
        result = self.classify(patient(), reviewed=[row])
        self.assertEqual(result["gene_status"], "unresolved")
        self.assertEqual(result["association_status"], "unresolved")

    def test_reviewed_prior_pair_overrides_first_observed_gene(self):
        result = self.classify(patient(), reviewed=[report(["association", "HGNC:1", "OMIM:1"])])
        self.assertEqual(result["stratum"], "known_association")
        self.assertEqual(result["gene_status"], "known")
        self.assertEqual(result["basis"], "curated_evidence")

    def test_reviewed_pair_discovery_overrides_prior_cohort_pair(self):
        earlier = patient("retrospective", "10", "2010-01-01")
        reviewed = [report(["gene", "HGNC:1"]), discovery(["association", "HGNC:1", "OMIM:1"])]
        result = self.classify(patient(), [earlier], reviewed)
        self.assertEqual(result["stratum"], "new_association_known_gene")
        self.assertEqual(result["basis"], "curated_evidence")

    def test_conflicting_reviewed_evidence_stays_unresolved(self):
        result = self.classify(patient(), reviewed=[report(["gene", "HGNC:1"]), discovery(["gene", "HGNC:1"])])
        self.assertEqual(result["gene_status"], "unresolved")

    def test_disputed_association_cannot_be_reintroduced_by_proxy(self):
        records = test_curations.CurationTests().records({"classification_title": "Disputed Evidence"})
        result = self.classify(patient(), [patient("prior", "10", "2010-01-01")], records)
        self.assertEqual(result["stratum"], "unresolved")
        self.assertEqual(result["association_status"], "unresolved")

    def test_uncertain_publication_is_neither_classified_nor_historical_evidence(self):
        earlier = patient("prior", "10", "2010-01-01")
        earlier["publication"]["requires_verification"] = True
        result = self.classify(patient(), [earlier])
        self.assertEqual(result["stratum"], "new_disease_gene")
        self.assertEqual(earlier["novelty"]["stratum"], "unresolved")

    def test_mixed_disease_associations_remain_unresolved(self):
        case = patient()
        case["diseases"].append({"id": "OMIM:2"})
        result = self.classify(case, [patient("prior", "10", "2010-01-01")])
        self.assertEqual(result["stratum"], "unresolved")
        self.assertEqual(result["basis"], "unresolved")
