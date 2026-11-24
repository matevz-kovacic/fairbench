"""Translate dated HPO gene-disease exports into LIRICAL's MedGen input format."""

import csv
import re

from common import files


def read(source):
    associations, excluded = set(), 0

    with source.open(encoding="utf-8-sig", newline="") as stream:
        rows = csv.DictReader(stream, delimiter="\t")

        if not {"ncbi_gene_id", "disease_id", "association_type", "source"} <= set(rows.fieldnames or ()):
            raise ValueError("Unrecognized historical gene-disease columns")

        for row in rows:
            disease = row["disease_id"]

            if not disease.startswith("OMIM:"):
                excluded += 1
                continue

            gene = row["ncbi_gene_id"].removeprefix("NCBIGene:")

            if not re.fullmatch(r"[1-9][0-9]*", gene) or not re.fullmatch(r"OMIM:[0-9]{6}", disease):
                raise ValueError("Malformed gene or disease identifier")

            match row["association_type"]:
                case "MENDELIAN" | "POLYGENIC" as kind:
                    associations.add((disease, "NCBIGene:" + gene, kind))

                case _:
                    raise ValueError("Unsupported OMIM association type: " + row["association_type"])

    if not associations:
        raise ValueError("Historical file contains no usable OMIM associations")

    return associations, excluded


def convert(source, destination):
    associations, excluded = read(source)

    with files.atomic_file(destination) as temporary, temporary.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.writer(stream, delimiter="\t", lineterminator="\n")
        writer.writerow(("#MIM number", "GeneID", "type", "Source", "MedGenCUI", "Comment"))

        for disease, gene, kind in sorted(associations):
            comment = "susceptibility" if kind == "POLYGENIC" else "-"
            writer.writerow((disease.split(":")[1], gene.split(":")[1], "phenotype", "HPO dated export", "-", comment))

    return {"omim_associations": len(associations), "excluded_non_omim_rows": excluded,
            "policy": "Preserve every dated OMIM gene-disease pair and its Mendelian/polygenic type; Orphanet is disabled."}
