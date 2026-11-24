"""
Unit: original_benchmarks.lirical.dataset_normalization.ontology
Layer: Adapter
Purpose: Normalize documented legacy OBO syntax without adding later knowledge.
Contract: Active canonical IDs take precedence over colliding aliases; malformed
          obsolete redirects stay unresolved. Preserve the ontology relation types.
"""

import re
from datetime import datetime

from common import files
from common.hpo import ontology


def dates(raw):
    header = raw.decode("utf-8-sig").split("[Term]", 1)[0]
    labels = re.findall(r"(?:releases/|data-version:\s*)(\d{4}-\d{2}-\d{2})", header)
    value = re.search(r"^date:\s*(\d{2}:\d{2}:\d{4})", header, re.MULTILINE)

    if value:
        labels.append(datetime.strptime(value[1], "%d:%m:%Y").date().isoformat())

    return sorted(set(labels))


def read(raw, path, date_bound):
    # Phase 1: Identify original primary IDs and repair legacy header syntax.
    text = raw.decode("utf-8-sig")
    header, *blocks = text.split("[Term]")
    repairs = []
    header, subsets = _header(header, repairs)
    active = {found[1] for block in blocks if (found := re.search(r"^id: (HP:\d{7})$", block, re.MULTILINE))
              and not re.search(r"^is_obsolete: true$", block, re.MULTILINE)}

    # Phase 2: Repair nonsemantic aliases, self edges and subset identifiers.
    normalized = [header]

    for block in blocks:
        owner = re.search(r"^id: (HP:\d{7})$", block, re.MULTILINE)
        owner = owner[1] if owner else None
        lines = [result for line in block.splitlines() if (result := _line(line, owner, active, subsets, repairs)) is not None]
        normalized.append("\n".join(lines) + "\n")

    # Phase 3: Publish locally and verify that no primary term was added or removed.
    if "data-version:" not in header:
        normalized[0] = "data-version: archived/" + date_bound + "\n" + normalized[0]

    with files.atomic_file(path) as temporary:
        temporary.write_text("[Term]".join(normalized), encoding="utf-8")

    graph = ontology.read(path)

    if set(graph.parents) != active:
        raise ValueError("Legacy ontology normalization changed the active primary IDs")

    return graph, {"version": graph.version, "header_dates": dates(raw), "repairs": repairs,
                   "active_terms": len(graph.parents), "ambiguous_redirects": graph.ambiguous}


def _header(header, repairs):
    empty_alias = re.compile(r'AnnotationAssertion\(<http://www\.geneontology\.org/formats/oboInOwl#hasAlternativeId> <([^>]+)> \\"\\"\)')

    for match in empty_alias.finditer(header):
        repairs.append({"kind": "empty_owl_alternate_identifier", "owner": match[1]})

    header = empty_alias.sub("", header)
    subsets = {}

    for match in re.finditer(r'^subsetdef: (.+?) (".*")$', header, re.MULTILINE):
        original = match[1]
        identifier = "_".join(original.split())

        if original != identifier:
            subsets[original] = identifier
            header = header.replace(match[0], "subsetdef: " + identifier + " " + match[2])
            repairs.append({"kind": "subset_identifier_spaces", "original": original, "identifier": identifier})

    return header, subsets


def _line(line, owner, active, subsets, repairs):
    key, _, value = line.partition(": ")

    if key == "alt_id" and (not value or re.fullmatch(r"HP:\d{7}", value.split()[0]) is None):
        repairs.append({"kind": "invalid_alternate_identifier", "owner": owner, "alias": value})

        return None

    if key == "alt_id" and value in active and owner:
        kind = "self_alias" if value == owner else "alias_collides_with_active_id"
        repairs.append({"kind": kind, "owner": owner, "alias": value})

        return None

    if key == "is_a" and owner and value.split()[0] == owner:
        repairs.append({"kind": "self_edge", "owner": owner})

        return None

    if key == "replaced_by" and (not value or re.fullmatch(r"HP:\d{7}", value.split()[0]) is None):
        repairs.append({"kind": "invalid_obsolete_replacement", "line": line})

        return None

    if key == "subset" and value in subsets:
        return "subset: " + subsets[value]

    return line
