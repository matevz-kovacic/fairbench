"""Invoke the unmodified native implementation with explicit Entrez candidates."""

import math
import sys
from contextlib import ExitStack, contextmanager

from .. import engine
from patients import phenotypes as signed_phenotypes


@contextmanager
def session(executable, snapshot):
    with engine.load(executable) as Phrank:
        # Upstream load_maps does not close its input. Own its handles without changing scoring code.
        utilities = sys.modules[Phrank.__module__ + ".utils"]

        with ExitStack() as inputs:
            utilities.open = lambda *args, **kwargs: inputs.enter_context(open(*args, **kwargs))

            try:
                model = Phrank(str(snapshot.dag), geneannotationsfile=str(snapshot.annotations))

            finally:
                del utilities.open

        if set(model._gene_pheno_map) != set(snapshot.genes):
            raise ValueError("Native Phrank loaded a different candidate namespace or gene set")

        yield model


def phenotypes(patient, snapshot):
    sign_report = signed_phenotypes.evidence(patient, uses_negatives=False,
        reason="Phrank 1.6 rank_genes accepts an unsigned observed-phenotype set")
    original = sign_report["source_observed_hpo_ids"]
    mapped = {term: snapshot.ontology.resolve(term) for term in original}
    # Unknown historical terms have no edges or annotations, so native Phrank gives them zero information.
    query = {target or source for source, target in mapped.items()}
    evidence = {"phenotype_input": sign_report, "source_hpo_ids": original, "query_hpo_ids": sorted(query),
                "mapped_hpo_ids": {source: target for source, target in mapped.items() if target and source != target},
                "unavailable_hpo_ids": [source for source, target in mapped.items() if target is None]}

    return query, evidence


def run(patient, snapshot, model):
    query, evidence = phenotypes(patient, snapshot)
    scores = model.rank_genes(set(snapshot.genes), query, normalized=False, baseline=False)

    if len(scores) != len(snapshot.genes) or {gene for _, gene in scores} != set(snapshot.genes):
        raise ValueError("Phrank did not return exactly the requested candidate genes")

    candidates = []

    for score, gene in scores:
        if not math.isfinite(score) or score < 0:
            raise ValueError("Native Phrank returned an invalid score")

        candidates.append({"id": gene, "identifiers": {"entrez_id": gene}, "score": score})

    diagnostics = {**evidence, "mode": "phenotype_only_direct_gene", "candidate_policy": "snapshot_annotated_genes",
                   "identifier_namespace": "NCBI Gene / Entrez", "native_candidate_count": len(candidates),
                   "positive_score_count": sum(row["score"] > 0 for row in candidates),
                   "top_candidates": [{**row, "source_symbols": snapshot.genes[row["id"]]} for row in candidates[:10]],
                   "score_validation": {"status": "not_run", "reason": "software_validation_only"}}

    return candidates, diagnostics
