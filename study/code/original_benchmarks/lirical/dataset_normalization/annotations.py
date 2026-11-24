"""
Unit: original_benchmarks.lirical.dataset_normalization.annotations
Layer: Adapter
Purpose: Project modern or legacy annotations into the original parser's schema.
Contract: Name each column explicitly. Preserve negation and frequencies; resolve
          terms only against this state. Record every lossy projection.
"""

import re
from collections import Counter

from common import files


HEADER = "DatabaseID\tDiseaseName\tQualifier\tHPO_ID\tReference\tEvidence\tOnset\tFrequency\tSex\tModifier\tAspect\tBiocuration"
LABELS = {"very rare": 1, "rare": 5, "occasional": 7.5, "frequent": 33, "typical": 50,
          "variable": 50, "common": 75, "hallmark": 90, "obligate": 100}
SPELLINGS = {"occaisonal": "occasional", "occasionally": "occasional", "freqeunt": "frequent"}
MODIFIERS = {"MILD": "HP:0012825", "MODERATE": "HP:0012826", "SEVERE": "HP:0012828",
             "PROFOUND": "HP:0012829", "EPISODIC": "HP:0025303", "PROGRESSIVE": "HP:0003676",
             "NONPROGRESSIVE": "HP:0003680", "RECURRENT": "HP:0031796", "BILATERAL": "HP:0012832",
             "DISTAL": "HP:0012839", "PROXIMAL": "HP:0012840", "REFRACTORY": "HP:0031375",
             "CHRONIC": "HP:0011010", "GENERALIZED": "HP:0012837"}


def write(raw, graph, path, *, legacy):
    text, encoding = _text(raw, legacy)
    counters = {key: Counter() for key in ("source_layouts", "excluded_terms", "redirected_terms", "frequency_conversions",
                                          "defaulted_frequencies", "qualifiers", "unavailable_modifiers")}
    rows = []

    for line in text.splitlines():
        fields = line.split("\t")

        if not line or line.startswith("#") or fields[0].lower() in ("databaseid", "database_id", "database-id"):
            continue

        row = _legacy(fields, graph, counters) if legacy else _modern(fields)

        if row is None:
            continue

        term = graph.resolve(row[3])

        if term is None:
            counters["excluded_terms"][row[3]] += 1
            continue

        if term != row[3]:
            counters["redirected_terms"][row[3] + " -> " + term] += 1

        row[3] = term
        row[7] = frequency(row[7], counters)
        counters["qualifiers"][row[2]] += 1
        rows.append(row)

    if not rows:
        raise ValueError("No disease annotations survived source normalization")

    with files.atomic_file(path) as temporary:
        temporary.write_text(HEADER + "\n" + "\n".join("\t".join(row) for row in rows) + "\n", encoding="utf-8")

    return {"schema": "legacy" if legacy else "hpoa12", "source_encoding": encoding, "rows": len(rows),
            "diseases": len({row[0] for row in rows}), **{key: dict(value) for key, value in counters.items()}}


def _text(raw, legacy):
    try:
        return raw.decode("utf-8-sig"), "utf-8"

    except UnicodeDecodeError:
        if not legacy:
            raise

        return raw.decode("iso-8859-1"), "iso-8859-1 legacy fallback"


def _legacy(fields, graph, counters):
    if fields[0] not in {"MIM", "OMIM", "DECIPHER"}:
        return None

    match len(fields):
        case 12:
            counters["source_layouts"]["legacy12_without_onset_or_frequency"] += 1
            fields = fields[:7] + ["", ""] + fields[7:]

        case 14:
            counters["source_layouts"]["legacy14"] += 1

        case _:
            raise ValueError("Unknown legacy HPO annotation field count")

    if fields[9] or fields[10] not in {"O", "P", "I", "C", "M"}:
        raise ValueError("Unknown legacy HPO annotation layout")

    qualifier = fields[3].upper()

    if qualifier not in {"", "NOT"} and qualifier not in MODIFIERS:
        raise ValueError("Unknown legacy qualifier: " + qualifier)

    modifier = MODIFIERS.get(qualifier, "")

    if modifier and not graph.resolve(modifier):
        counters["unavailable_modifiers"][modifier] += 1
        modifier = ""

    curator = (fields[13] or "unknown") + "[" + fields[12].replace(".", "-") + "]"

    database = "OMIM" if fields[0] == "MIM" else fields[0]

    return [database + ":" + fields[1], fields[2], "NOT" if qualifier == "NOT" else "", fields[4],
            fields[5], fields[6], fields[7], fields[8], "", modifier,
            "P" if fields[10] == "O" else fields[10], curator]


def _modern(fields):
    if fields[0].split(":")[0] not in {"OMIM", "DECIPHER"}:
        return None

    if len(fields) != 12 or fields[2] not in {"", "NOT"}:
        raise ValueError("Unknown modern HPO annotation layout")

    return fields


def frequency(value, counters):
    value = value.strip()
    label = SPELLINGS.get(value.lower(), value.lower())

    if label in LABELS:
        counters["frequency_conversions"][value] += 1

        return str(LABELS[label]) + "%"

    if re.fullmatch(r"\d+ of \d+", label):
        counters["frequency_conversions"][value] += 1

        return label.replace(" of ", "/")

    interval = re.fullmatch(r"([\d.]+)%?-([\d.]+)%", value)

    if interval:
        counters["frequency_conversions"][value] += 1

        return str((float(interval[1]) + float(interval[2])) / 2) + "%"

    if not value or re.fullmatch(r"HP:004028[0-5]|\d+(\.\d+)?\s*%|\d+/[1-9]\d*", value):
        return value

    counters["defaulted_frequencies"][value] += 1

    return ""
