"""
Unit: original_benchmarks.exomiser.measurement.ranking
Layer: Core
Purpose: Apply the original PhEval gene matching, rounding and worst-tie rules.
Contract: Combined scores are rounded before ranking; causal identity matches
          either the original Ensembl identifier or the original gene symbol.
"""

from collections import Counter
import math


def native(document):
    genes = document if isinstance(document, list) else document["genes"]
    scores = {}

    for gene in genes:
        if "combinedScore" not in gene:
            continue

        key = (gene["geneIdentifier"]["geneId"], gene["geneSymbol"])

        if key in scores:
            raise ValueError("Native output repeats a gene identity")

        # Review note: Keep the reproduced benchmark's endpoint
        # PhEval rounds before assigning descending worst-tie ranks. Replacing this
        # with the main study's fractional-credit rule would change the reproduced
        # comparison. Agreement here is at four decimals, not unrounded equality.
        score = round(gene["combinedScore"], 4)

        if not math.isfinite(score):
            raise ValueError("Native output contains a non-finite score")

        scores[key] = score

    ranks = tie_ranks(scores.values())

    return [{"gene_identifier": identifier, "gene_symbol": symbol, "score": score, "rank": ranks[score]}
            for (identifier, symbol), score in scores.items()]


def tie_ranks(scores):
    counts = Counter(scores)
    ranks = {}
    total = 0

    for score in sorted(counts, reverse=True):
        total += counts[score]
        ranks[score] = total

    return ranks


def truth(case, rows):
    identifiers = {_ensembl_identifier(value) for gene in case["genes"]
                   for value in [gene.get("valueId", ""), *gene.get("alternateIds", [])] if "ENSG" in value}
    symbols = {gene["symbol"] for gene in case["genes"] if gene.get("symbol")}
    hits = [row["rank"] for row in rows if row["gene_identifier"] in identifiers or row["gene_symbol"] in symbols]

    return min(hits, default=None)


def _ensembl_identifier(value):
    prefix, separator, identifier = value.partition(":")

    return identifier if separator and prefix.casefold() == "ensembl" else value


def compare(published, observed):
    mismatches = list(differences(published, observed))

    return {"published_candidates": len(published), "native_candidates": len(observed),
            "all_gene_scores_and_ranks_match": not mismatches, "mismatch_count": len(mismatches),
            "first_mismatches": mismatches[:5]}


def differences(published, observed):
    original = {(row["gene_identifier"], row["gene_symbol"]): (row["score"], row["rank"]) for row in published}
    replayed = {(row["gene_identifier"], row["gene_symbol"]): (row["score"], row["rank"]) for row in observed}

    if len(original) != len(published) or len(replayed) != len(observed):
        raise ValueError("Gene comparison contains duplicate identities")

    for key in sorted(original.keys() | replayed.keys()):
        if original.get(key) != replayed.get(key):
            yield {"gene_identifier": key[0], "gene_symbol": key[1],
                   "published": original.get(key), "native": replayed.get(key)}
