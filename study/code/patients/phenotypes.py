"""Preserve explicit phenotype signs independently of each engine's capability."""

import hashlib
import json
import re

POLICY = "explicit-phenotype-signs-v1"
IDENTIFIER = re.compile(r"HP:[0-9]{7}\Z")


def extract(packet):
    positive, negative = set(), set()
    for feature in packet.get("phenotypicFeatures", []):
        excluded = feature.get("excluded", False)
        if type(excluded) is not bool:
            raise ValueError("Phenotype excluded flag must be Boolean")
        # This catalogue consumes Phenopacket Store v2, not legacy v1 negated fields.
        if "negated" in feature:
            raise ValueError("Legacy negated field in a v2 patient; explicit conversion required")
        term = feature.get("type", {}).get("id", "")
        if not IDENTIFIER.fullmatch(term):
            raise ValueError("Invalid signed phenotype identifier: " + str(term))
        (negative if excluded else positive).add(term)
    if positive & negative:
        raise ValueError("Contradictory positive and negative phenotypes: " + ",".join(sorted(positive & negative)))
    return sorted(positive), sorted(negative)


def signed(patient):
    if isinstance(patient, dict):
        positive, negative = patient.get("hpo_ids"), patient.get("excluded_hpo_ids")
    else:
        positive, negative = patient.hpo_ids, getattr(patient, "excluded_hpo_ids", None)
    # Review note: Missing sign provenance differs from an empty negative list
    # An empty list means the source explicitly supplied no absent terms.
    # A missing field can be an old input that silently discarded them. Refuse
    # that legacy input; do not make the historical omission look intentional.
    if negative is None:
        raise ValueError("Legacy patient lacks explicit negative-phenotype provenance; prepare signed inputs first")
    for values in (positive, negative):
        if not isinstance(values, (list, tuple)) or any(not isinstance(t, str) or not IDENTIFIER.fullmatch(t) for t in values):
            raise ValueError("Invalid signed patient phenotype list")
    if set(positive) & set(negative):
        raise ValueError("Contradictory positive and negative patient phenotypes")
    return sorted(set(positive)), sorted(set(negative))


def evidence(patient, *, uses_negatives, reason):
    positive, negative = signed(patient)
    payload = {"policy": POLICY, "observed": positive, "excluded": negative}
    return {"policy": POLICY, "source_observed_hpo_ids": positive,
            "source_excluded_hpo_ids": negative, "negative_terms_supported": uses_negatives,
            "negative_terms_not_used": [] if uses_negatives else negative,
            "capability_basis": reason,
            "signed_input_sha256": hashlib.sha256(json.dumps(payload, sort_keys=True).encode()).hexdigest()}
