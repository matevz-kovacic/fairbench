"""Retain the causal gene's entire tie group among unique scored candidates."""

import math


def rank(candidates, truth):
    result = evaluate(candidates, truth)

    return result["correct_gene_rank"], result["candidate_count"]


def evaluate(candidates, truth):
    """Keep native precision; neither input ordering nor gene names resolve ties."""
    seen = set()
    matches = []

    for candidate in candidates:
        if candidate["id"] in seen or not math.isfinite(candidate["score"]):
            raise ValueError("Candidate output has duplicate genes or invalid scores")

        seen.add(candidate["id"])
        if matches_truth(candidate, truth):
            matches.append(candidate)

    if len(matches) > 1:
        raise ValueError("Multiple candidates match the expected gene")

    if not matches:
        return {"correct_gene_rank": None, "candidate_count": len(candidates), "outcome": "not_ranked",
                "higher_score_count": None, "tied_score_count": 0}

    # Review note: Ties retain native precision
    # The displayed best rank alone is insufficient for Top-k accuracy.
    # Keep the entire equal-score group so metrics.credit can assign expected
    # credit without alphabetical ordering, extra rounding, or random tie breaks.
    score = matches[0]["score"]
    higher = sum(candidate["score"] > score for candidate in candidates)
    tied = sum(candidate["score"] == score for candidate in candidates)

    return {"correct_gene_rank": higher + 1, "candidate_count": len(candidates), "outcome": "ranked",
            "higher_score_count": higher, "tied_score_count": tied}


def matches_truth(candidate, truth):
    """Use the strongest shared namespace; Entrez groups can contain many genes.

    HGNC is preferred, then Ensembl, then Entrez when no stronger common key is
    available. A shared Entrez identifier cannot override a different Ensembl
    gene. Multiple candidates matching the preferred identity remain an error.
    """
    identities = candidate["identifiers"]

    for key in ("hgnc_id", "ensembl_id", "entrez_id"):
        if identities.get(key) and truth.get(key):
            return identities[key] == truth[key]

    return False
