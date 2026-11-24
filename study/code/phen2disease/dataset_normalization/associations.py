"""Build disease phenotypes and gene links from the same dated annotation rows."""

import csv
import re
from collections import Counter, defaultdict

from common.hpo.gene_annotations import ENTREZ, layout
from common.hpo.ontology import IDENTIFIER


DISEASE = re.compile(r"(?:OMIM|ORPHA|DECIPHER):[1-9][0-9]*\Z")


def read(path, ontology):
    diseases, associations, genes = defaultdict(set), defaultdict(set), defaultdict(set)
    counts, unresolved = Counter(), Counter()

    with path.open(encoding="utf-8-sig", newline="") as stream:
        kind, columns, gene_key, symbol_key, term_key = layout(stream.readline().rstrip("\r\n"))

        match kind:
            case "legacy_nine_columns":
                disease_key = "disease-ID for link"

            case "named_six_columns":
                disease_key = "disease_id"

            case _:
                raise ValueError("Phen2Disease requires dated disease identifiers; the four-column gene export cannot supply them")

        for number, values in enumerate(csv.reader(stream, delimiter="\t"), 2):
            if not values or values[0].startswith("#"):
                continue

            if len(values) != len(columns):
                raise ValueError("Annotation column count changed at line " + str(number))

            row = dict(zip(columns, values))
            gene, term, disease, symbol = row[gene_key], row[term_key], row[disease_key], row[symbol_key]

            if not ENTREZ.fullmatch(gene) or not IDENTIFIER.fullmatch(term) or not DISEASE.fullmatch(disease) or not symbol:
                raise ValueError("Invalid gene, phenotype or disease identifier at line " + str(number))

            counts["source_rows"] += 1
            resolved = ontology.resolve(term)

            if resolved is None:
                if term not in ontology.unresolved:
                    raise ValueError("Annotation references a term absent from its dated ontology: " + term)

                unresolved[term] += 1
                continue

            counts["resolved_alias_rows"] += int(term != resolved)
            # Review note: Annotation membership is not patient phenotype sign
            # This adapter uses gene-export row membership, not its frequency column,
            # to form profiles. A 0/N frequency is therefore not treated as a negative
            # patient observation. Document this convention separately from signed inputs.
            diseases[disease].add(resolved)
            associations[disease].add(gene)
            genes[gene].add(symbol)

    if not diseases or not genes:
        raise ValueError("No usable dated disease/gene/phenotype associations")

    report = {"layout": kind, **counts, "diseases": len(diseases), "candidate_genes": len(genes),
              "disease_phenotype_pairs": sum(map(len, diseases.values())),
              "disease_gene_pairs": sum(map(len, associations.values())),
              "omitted_unresolved_rows": sum(unresolved.values()), "unresolved_annotation_terms": dict(sorted(unresolved.items()))}

    return (_ordered(diseases), _ordered(associations), _ordered(genes), report)


def _ordered(mapping):
    return {key: tuple(sorted(values)) for key, values in sorted(mapping.items())}
