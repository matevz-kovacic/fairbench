"""Supply dated inputs to pinned native kernels; never select candidates from truth."""

import math
from contextlib import contextmanager

from .model import Model
from patients import phenotypes as signed_phenotypes


@contextmanager
def session(executable, snapshot, analysis):
    model = Model(snapshot, executable, analysis)

    try:
        yield model

    finally:
        model.close()


def phenotypes(patient, snapshot):
    sign_report = signed_phenotypes.evidence(patient, uses_negatives=False,
        reason="Pinned Phen2Disease scoring kernels accept unsigned observed-phenotype queries")
    original = sign_report["source_observed_hpo_ids"]
    mapped = {term: snapshot.ontology.resolve(term) for term in original}
    query = sorted({target or source for source, target in mapped.items()})

    return query, {"phenotype_input": sign_report, "source_hpo_ids": original, "query_hpo_ids": query,
                   "mapped_hpo_ids": {source: target for source, target in mapped.items() if target and target != source},
                   "unavailable_hpo_ids": [source for source, target in mapped.items() if target is None]}


def run(patient, snapshot, model):
    query, evidence = phenotypes(patient, snapshot)
    scores, disease_scores, filtered = model.score(query)

    if set(scores) != set(snapshot.genes):
        raise ValueError("Native Phen2Disease gene candidates differ from the dated Entrez association set")

    candidates = []

    for gene, score in scores.items():
        if not math.isfinite(score) or not 0 <= score <= 2 + 1e-12:
            raise ValueError("Native Phen2Disease returned an invalid score")

        winners = [disease for disease in model.gene_diseases[gene] if disease_scores[disease] == score]
        candidates.append({"id": gene, "identifiers": {"entrez_id": gene}, "score": score, "best_diseases": winners})

    candidates.sort(key=lambda row: (-row["score"], row["id"]))
    diagnostics = {**evidence, "used_hpo_ids": filtered,
                   "unannotated_hpo_ids": [term for term in query if term not in model.information],
                   "mode": "phenotype_only_released_integrated", "candidate_policy": "snapshot_disease_associated_genes",
                   "identifier_namespace": "NCBI Gene / Entrez", "native_candidate_count": len(candidates),
                   "positive_score_count": sum(row["score"] > 0 for row in candidates),
                   "top_candidates": [{**row, "source_symbols": snapshot.genes[row["id"]]} for row in candidates[:10]],
                   "similarity_cache": model.similarity.cache_info()._asdict(),
                   "score_validation": {"status": "not_run", "reason": "software_validation_only"}}

    return candidates, diagnostics
