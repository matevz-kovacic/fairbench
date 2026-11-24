"""Adapt named HGNC columns to the positional layout used by Phenol 2.1.4."""

from pathlib import Path

from common import files


# The pinned reader takes HGNC ID at 0, symbol at 1 and Entrez ID at 18.
# New HGNC releases omit location_sortable, shifting Entrez ID to 17.
COLUMNS = (
    "hgnc_id", "symbol", "name", "locus_group", "locus_type", "status", "location", "location_sortable",
    "alias_symbol", "alias_name", "prev_symbol", "prev_name", "gene_group", "gene_group_id",
    "date_approved_reserved", "date_symbol_changed", "date_name_changed", "date_modified", "entrez_id",
)


def convert(source, destination):
    header, rows = _read(source)
    source_count = len(rows)
    rows, resolutions = _resolve(rows)
    columns = [*COLUMNS, *(name for name in header if name not in COLUMNS)]

    with files.atomic_file(destination) as temporary, temporary.open("w", encoding="utf-8", newline="\n") as writing:
        writing.write("\t".join(columns) + "\n")

        for row in rows:
            writing.write("\t".join(row.get(name, "") for name in columns) + "\n")

    return {"operation": "phenol_2_1_4_column_layout", "source_rows": source_count, "rows": len(rows),
            "rows_with_entrez": sum(bool(row["entrez_id"]) for row in rows), "merged_identifiers": resolutions,
            "added_empty_columns": [name for name in columns if name not in header]}


def _read(source):
    rows = []

    with source.open(encoding="utf-8") as reading:
        header = reading.readline().rstrip("\r\n").split("\t")

        if len(set(header)) != len(header) or not {"hgnc_id", "symbol", "entrez_id"}.issubset(header):
            raise ValueError("HGNC table requires unique headers including hgnc_id, symbol and entrez_id")

        for number, line in enumerate(reading, 2):
            values = line.rstrip("\r\n").split("\t")

            if len(values) != len(header):
                raise ValueError("HGNC row has a different column count at line " + str(number))

            row = dict(zip(header, values))
            entrez = row["entrez_id"]

            if not row["hgnc_id"].startswith("HGNC:") or not row["symbol"] or (entrez and not entrez.isdecimal()):
                raise ValueError("Malformed HGNC gene identifier at line " + str(number))

            rows.append(row)

    return header, rows


def _resolve(rows):
    """Use documented NCBI merges only; refuse unrecognized ambiguous mappings."""
    evidence = files.read_json(Path(__file__).with_name("gene_merges.json"))
    grouped = {}

    for row in rows:
        if row["entrez_id"]:
            grouped.setdefault(row["entrez_id"], []).append(row)

    removed = set()
    resolutions = []

    for entrez, candidates in grouped.items():
        if len(candidates) == 1:
            continue

        known = evidence.get(entrez)
        symbols = {row["symbol"] for row in candidates}

        if known is None or symbols != set(known["symbols"]) or len(candidates) != len(symbols):
            raise ValueError("Ambiguous HGNC mapping requires source evidence for Entrez ID " + entrez)

        canonical = next(row for row in candidates if row["symbol"] == known["canonical_symbol"])

        if canonical["hgnc_id"] != known["canonical_hgnc_id"]:
            raise ValueError("HGNC merge evidence disagrees with the canonical identifier: " + entrez)

        for row in candidates:
            if row is not canonical:
                removed.add(row["hgnc_id"])

        resolutions.append({"entrez_id": entrez, **known})

    return [row for row in rows if row["hgnc_id"] not in removed], resolutions
