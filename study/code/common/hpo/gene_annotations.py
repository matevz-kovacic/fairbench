"""Explicit column contracts for dated HPO gene annotation releases."""

import re


ENTREZ = re.compile(r"[1-9][0-9]*\Z")
MODERN = ("ncbi_gene_id", "gene_symbol", "hpo_id", "hpo_name", "frequency", "disease_id")
LEGACY = ("entrez-gene-id", "entrez-gene-symbol", "HPO-Term-ID", "HPO-Term-Name", "Frequency-Raw",
          "Frequency-HPO", "Additional Info from G-D source", "G-D source", "disease-ID for link")



def layout(header):
    match header:
        case value if value.startswith("#Format: "):
            columns = tuple(value.removeprefix("#Format: ").split("<tab>"))

            if columns != LEGACY:
                raise ValueError("Unknown legacy gene annotation header")

            return "legacy_nine_columns", columns, LEGACY[0], LEGACY[1], LEGACY[2]

        case value:
            columns = tuple(value.split("\t"))

            match len(columns), set(columns):
                case 4, names if names == set(MODERN[:4]):
                    layout = "named_four_columns"

                case 6, names if names == set(MODERN):
                    layout = "named_six_columns"

                case _:
                    raise ValueError("Unknown gene annotation header")

            return layout, columns, "ncbi_gene_id", "gene_symbol", "hpo_id"
