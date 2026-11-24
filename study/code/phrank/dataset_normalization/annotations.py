"""Normalize explicit historical column layouts to Phrank's HPO/Entrez pairs."""

import csv
from collections import Counter, defaultdict

from common.hpo.ontology import IDENTIFIER
from common.hpo.gene_annotations import ENTREZ, LEGACY, MODERN, layout as _layout




def read(path, ontology):
    pairs, genes, counts = set(), defaultdict(set), Counter()
    omitted = Counter()

    with path.open(encoding="utf-8-sig", newline="") as stream:
        header = stream.readline().rstrip("\r\n")
        layout, columns, gene_key, symbol_key, phenotype_key = _layout(header)

        for number, values in enumerate(csv.reader(stream, delimiter="\t"), 2):
            if not values or values[0].startswith("#"):
                continue

            if len(values) != len(columns):
                raise ValueError("Annotation column count changed at line " + str(number))

            row = dict(zip(columns, values))
            gene, term, symbol = row[gene_key], row[phenotype_key], row[symbol_key]

            if not ENTREZ.fullmatch(gene) or not IDENTIFIER.fullmatch(term) or not symbol:
                raise ValueError("Invalid Entrez/HPO identity at annotation line " + str(number))

            counts["source_rows"] += 1
            resolved = ontology.resolve(term)

            if resolved is None:
                if term not in ontology.unresolved:
                    raise ValueError("Annotation references a term absent from its dated ontology: " + term)

                omitted[term] += 1
                continue

            counts["resolved_alias_rows"] += int(term != resolved)
            pairs.add((resolved, gene))
            genes[gene].add(symbol)

    if not pairs:
        raise ValueError("No usable Phrank gene annotations")

    counts.update(unique_pairs=len(pairs), candidate_genes=len(genes))

    return pairs, {gene: sorted(symbols) for gene, symbols in sorted(genes.items())}, {
        "layout": layout, **counts, "unresolved_annotation_terms": dict(sorted(omitted.items())),
        "omitted_unresolved_rows": sum(omitted.values()),
        "duplicate_pairs_collapsed": counts["source_rows"] - sum(omitted.values()) - len(pairs)}

