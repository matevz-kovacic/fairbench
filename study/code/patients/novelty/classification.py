"""Freeze knowledge status at case publication with explicit unresolved cases."""

import hashlib
import json

from ..publication import same_work
from . import cohort


PROXY_REASONS = {"no_independent_prior_or_reviewed_first_report", "prior_patient_annotation_requires_review"}


def classify(patient, evidence, *, observations=None):
    published = patient.get("publication")
    gene = patient.get("truth")
    diseases = patient["diseases"]

    if not published or published.get("requires_verification") or not gene:
        return _result("unresolved", "unresolved", "unresolved", [], "patient_identity_or_date_unresolved")

    gene_subject = ("gene", gene["hgnc_id"])
    gene_status, gene_evidence, gene_reason, gene_basis = _resolve(published, gene_subject, evidence, observations)
    used = list(gene_evidence)
    association_states, disease_states = [], []
    resolution = {"gene": gene_reason, "associations": {}, "diseases": {}}
    bases = {"gene": gene_basis, "associations": {}, "diseases": {}}
    first_gene_report = gene_status == "new" and gene_basis == "curated_evidence"
    associations = _associations(published, gene, diseases, evidence, observations, first_gene_report)

    if gene_status == "new" and any(value[0] == "known" for value in associations.values()):
        gene_status = "unresolved"
        resolution["gene"] = "conflicting_prior_association"
        bases["gene"] = "unresolved"
        associations = _associations(published, gene, diseases, evidence, observations, False)

    for disease in diseases:
        association, held, reason, basis = associations[disease["id"]]
        used.extend(held)
        resolution["associations"][disease["id"]] = reason
        bases["associations"][disease["id"]] = basis
        disease_status, held, reason = _status(published, evidence.get(("disease", disease["id"]), []))
        used.extend(held)
        resolution["diseases"][disease["id"]] = reason
        bases["diseases"][disease["id"]] = "unresolved" if disease_status == "unresolved" else "curated_evidence"

        association_states.append(association)
        disease_states.append(disease_status)

    association = _unanimous(association_states)
    disease_status = _unanimous(disease_states)

    return _result(gene_status, association, disease_status, used,
                   "dated_evidence_and_cohort_observations" if used else "no_dated_evidence", resolution, bases)


def _associations(published, gene, diseases, evidence, observations, first_gene_report):
    return {disease["id"]: _resolve(published, ("association", gene["hgnc_id"], disease["id"]), evidence, observations,
                                    first_gene_report=first_gene_report) for disease in diseases}


def _resolve(published, subject, evidence, observations, *, first_gene_report=False):
    status, held, reason = _status(published, evidence.get(subject, []))

    if status != "unresolved":
        return status, held, reason, "curated_evidence"

    if any(row.get("assertion_state") == "disputes" for row in held):
        return status, held, "disputed_prior_association", "unresolved"

    if reason not in PROXY_REASONS:
        return status, held, reason, "unresolved"

    if first_gene_report:
        return "new", held, "reviewed_first_human_disease_gene_report", "curated_evidence"

    if observations is None:
        return status, held, reason, "unresolved"

    status, observed, reason = cohort.resolve(published, observations.get(subject, []))
    basis = "unresolved" if status == "unresolved" else "cohort_first_observed"

    return status, held + observed, reason, basis


def _status(published, records):
    disputes = [row for row in records if row.get("usable", True) and row.get("assertion_state") == "disputes"
                and row["upper"] < published["lower"]]
    disputed_pairs = {tuple(row["association_key"]) for row in disputes}
    contradicted = [row for row in records if row.get("assertion_state") == "supports"
                    and tuple(row["association_key"]) in disputed_pairs and row["upper"] < published["lower"]]
    usable = [row for row in records if row.get("usable", True) and row.get("assertion_state") != "disputes"
              and tuple(row.get("association_key", [])) not in disputed_pairs]
    undated = [row for row in records if not row.get("usable", True) and
               (row["source"] != "published_patient" or not same_work(published, row)
                and (not row.get("upper") or row["upper"] < published["lower"]))]
    independent = [row for row in usable if not same_work(published, row)]
    earlier = [row for row in independent if row["upper"] < published["lower"]]
    first_here = [row for row in usable if row["first_report"] and row["pmid"] == published["pmid"]]
    later_discovery = [row for row in independent if row["first_report"] and row["lower"] > published["upper"]]
    overlapping = [row for row in independent if row["lower"] <= published["upper"] and row["upper"] >= published["lower"]]
    earlier_version = [row for row in usable if row["pmid"] != published["pmid"] and same_work(published, row)
                       and row["lower"] < published["lower"]]

    match bool(earlier), bool(first_here), bool(later_discovery):
        case True, False, False:
            if not any(row["first_report"] for row in overlapping):
                return "known", [min(earlier, key=lambda row: (row["upper"], row["pmid"]))], "earlier_independent_human_report"

        case False, True, False:
            if not overlapping and not earlier_version:
                return "new", first_here, "reviewed_first_report_is_case_publication"

        case _:
            pass

    match bool(earlier or first_here or contradicted), bool(later_discovery), bool(overlapping), bool(earlier_version), bool(undated):
        case True, _, _, _, _:
            reason = "conflicting_or_ambiguous_first_report"

        case _, True, _, _, _:
            reason = "reviewed_first_report_postdates_case"

        case _, _, True, _, _:
            reason = "overlapping_publication_dates"

        case _, _, _, True, _:
            reason = "earlier_version_of_case_publication"

        case _, _, _, _, True:
            reason = ("prior_patient_annotation_requires_review" if all(row["source"] == "published_patient" for row in undated)
                      else "discovery_publication_date_unresolved")

        case _:
            reason = "no_independent_prior_or_reviewed_first_report"

    candidates = sorted(undated, key=lambda row: (row.get("upper") or "", row["pmid"]))[:1]

    return "unresolved", earlier + first_here + later_discovery + overlapping + earlier_version + candidates + contradicted + disputes, reason


def _unanimous(states):
    return states[0] if states and len(set(states)) == 1 else "unresolved"


def _result(gene, association, disease, evidence, reason, resolution=None, bases=None):
    bases = bases or {"gene": "unresolved", "associations": {}, "diseases": {}}

    match association, gene:
        case _, "new":
            stratum = "new_disease_gene"
            contributing = [bases["gene"]]

        case "known", _:
            stratum = "known_association"
            contributing = list(bases["associations"].values())

        case "new", "known":
            stratum = "new_association_known_gene"
            contributing = [bases["gene"], *bases["associations"].values()]

        case _:
            stratum = "unresolved"
            contributing = ["unresolved"]

    basis = ("unresolved" if stratum == "unresolved" else
             "cohort_first_observed" if "cohort_first_observed" in contributing else "curated_evidence")
    evidence = sorted({json.dumps(row, sort_keys=True) for row in evidence})
    record = {"stratum": stratum, "gene_status": gene, "association_status": association,
              "disease_status": disease, "reason": reason, "resolution": resolution or {},
              "basis": basis, "attribute_basis": bases,
              "evidence": [json.loads(row) for row in evidence]}
    record["evidence_id"] = hashlib.sha256(json.dumps(record, sort_keys=True).encode()).hexdigest()

    return record
