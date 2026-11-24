"""Read causal identity independently of whether its variants can form a VCF."""

from .models import UnsupportedPatient


def causal_interpretations(packet):
    for interpretation in packet.get("interpretations", []):
        for genomic in interpretation.get("diagnosis", {}).get("genomicInterpretations", []):
            if genomic.get("interpretationStatus") == "CAUSATIVE":
                yield genomic


def causal_gene(packet):
    genes = {}

    for genomic in causal_interpretations(packet):
        descriptor = genomic.get("variantInterpretation", {}).get("variationDescriptor", {})
        gene = descriptor.get("geneContext", genomic.get("geneDescriptor", {}))
        identifier = gene.get("valueId", "")
        genes.setdefault(identifier, set()).add(gene.get("symbol", ""))

    if len(genes) != 1 or not next(iter(genes)).startswith("HGNC:"):
        raise UnsupportedPatient("requires_one_identified_causal_gene")

    identifier = next(iter(genes))

    return identifier, ";".join(sorted(symbol for symbol in genes[identifier] if symbol))


def truth(packet, identifiers):
    hgnc, symbol = causal_gene(packet)
    gene = identifiers.get(hgnc)

    if not gene or gene["status"] != "Approved":
        raise UnsupportedPatient("causal_gene_not_in_frozen_identifiers")

    # A missing namespace is an input limitation, not a ranking failure.
    # Require representability before any tool receives the case.
    if any(not str(gene.get(key) or "").strip() for key in ("entrez_id", "ensembl_gene_id")):
        raise UnsupportedPatient("causal_gene_identifier_unrepresentable")

    return {"hgnc_id": hgnc, "symbol": gene["symbol"], "source_symbol": symbol,
            "entrez_id": gene["entrez_id"], "ensembl_id": gene["ensembl_gene_id"]}
