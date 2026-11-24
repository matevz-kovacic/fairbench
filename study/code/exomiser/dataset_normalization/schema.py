"""
Unit: exomiser.dataset_normalization.schema
Layer: Orchestrator
Purpose: Represent absent historical data in the schema the pinned consumer queries.
Contract: Only empty tables and the vendor's empty identifier default are allowed.
          Preserve every historical column and value. Work only on an unpublished
          converted database; independent inspection verifies each declared addition.
"""

from pathlib import Path

from ..adapters import java


def complete_missing_schema(base, component, engine, workspace, label):
    url = "jdbc:h2:file:" + base.as_posix() + ";IFEXISTS=TRUE;TRACE_LEVEL_FILE=0"
    execution = java.run(engine, "pinned", "CompleteHistoricalSchema", [url, component], workspace, label + "-schema")
    lines = Path(execution["log"]).read_text(encoding="utf-8").splitlines()
    additions = []
    for line in lines:
        if line.startswith("DEFAULT\t"):
            match line.split("\t"):
                case ["DEFAULT", "empty_table", table] if table in ("HP_ALT_IDS", "SV_FREQ", "SV_PATH"):
                    additions.append({"kind": "empty_table", "table": table})
                case ["DEFAULT", "empty_identifier", "SV_PATH", "VARIATION_ID"]:
                    additions.append({"kind": "empty_identifier", "table": "SV_PATH", "column": "VARIATION_ID"})
                case _:
                    raise ValueError("Unrecognized historical schema addition: " + line)
    if lines.count("SCHEMA_COMPLETE\t" + str(len(additions))) != 1:
        raise ValueError("Historical schema normalization did not complete")
    return additions
