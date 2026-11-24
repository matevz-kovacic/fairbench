"""
Unit: original_benchmarks.phen2disease.dataset_normalization.ontology
Layer: Adapter
Purpose: Normalize documented legacy OBO syntax without adding later knowledge.
Contract: Active canonical IDs take precedence over colliding aliases; malformed
          obsolete redirects stay unresolved. Preserve author part-of semantics.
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
    text = raw.decode("utf-8-sig")
    header, *blocks = text.split("[Term]")
    active = {found[1] for block in blocks if (found := re.search(r"^id: (HP:\d{7})$", block, re.MULTILINE))
              and not re.search(r"^is_obsolete: true$", block, re.MULTILINE)}
    repairs, normalized = [], [header]

    for block in blocks:
        owner = re.search(r"^id: (HP:\d{7})$", block, re.MULTILINE)
        lines = []

        for line in block.splitlines():
            key, _, value = line.partition(": ")

            if key == "alt_id" and value in active and owner and value != owner[1]:
                repairs.append({"kind": "alias_collides_with_active_id", "owner": owner[1], "alias": value})
                continue

            if key == "replaced_by" and re.fullmatch(r"HP:\d{7}", value.split()[0]) is None:
                repairs.append({"kind": "invalid_obsolete_replacement", "line": line})
                continue

            if key == "relationship" and value.startswith("part_of "):
                line = "is_a: " + value.split()[1]
                repairs.append({"kind": "part_of_edge_preserved", "owner": owner[1] if owner else None, "line": line})

            lines.append(line)

        normalized.append("\n".join(lines) + "\n")

    if "data-version:" not in header:
        normalized[0] = "data-version: archived/" + date_bound + "\n" + normalized[0]

    with files.atomic_file(path) as temporary:
        temporary.write_text("[Term]".join(normalized), encoding="utf-8")

    graph = ontology.read(path)

    if set(graph.parents) != active:
        raise ValueError("Legacy ontology normalization changed the active primary IDs")

    return graph, {"version": graph.version, "header_dates": dates(raw), "repairs": repairs,
                   "active_terms": len(graph.parents), "ambiguous_redirects": graph.ambiguous}
