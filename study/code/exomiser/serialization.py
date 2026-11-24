"""
Unit: exomiser.serialization
Layer: Shared pure helper
Purpose: Serialize clean records into deterministic JSON and tab-separated text.
Contract: No I/O or validation of external inputs. Preserve supplied row/column
          order, use LF newlines, and encode nested table values as JSON. Adapters
          own filesystem writes and their structured boundary errors.
"""

import csv
import io
import json


def json_text(value):
    serialized = json.dumps(value, indent=2, sort_keys=True)

    return serialized + "\n"


def tsv_text(rows, columns):
    stream = io.StringIO(newline="")
    writer = csv.DictWriter(stream, fieldnames=columns, delimiter="\t", lineterminator="\n")
    writer.writeheader()

    for row in rows:
        cells = {column: _cell(row[column]) for column in columns}
        writer.writerow(cells)

    return stream.getvalue()


def _cell(value):
    if isinstance(value, (dict, list, bool)):
        return json.dumps(value, sort_keys=True)

    return value
