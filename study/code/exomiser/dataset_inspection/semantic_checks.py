"""
Unit: exomiser.dataset_inspection.semantic_checks
Layer: Orchestrator
Purpose: Dispatch complete native-reader inspections and independent comparisons.
Contract: Read every record; no sampling or silent skipping. Hashes bind source
          bytes; conversions additionally require independent decoded agreement.
"""

from pathlib import Path

from ..adapters import files, inspection, java
from . import phenotype_models


def inspect(artifact, engine, workspace):
    match artifact["role"]:
        case "relational":
            result = _relational(artifact, engine, workspace)
            if artifact["component"] == "phenotype":
                result["native_models"] = phenotype_models.compare(artifact, engine, workspace)
            return result
        case "network":
            return _matrix(artifact, engine, workspace)
        case "transcripts":
            return _transcripts(artifact, engine, workspace)
        case "variants" if artifact["operation"] == "allele_migration":
            return _migration(artifact, engine, workspace)
        case "variants" | "clinvar":
            return _store(artifact, engine, workspace)
        case "support":
            return {"coverage": "complete byte identity with archive member", "files": artifact["files"]}
        case _:
            raise ValueError("No deep inspection for role " + artifact["role"])


def _relational(artifact, engine, workspace):
    defaults = artifact.get("schema_defaults", [])
    if defaults and artifact["operation"] != "h2_pagestore_upgrade":
        raise ValueError("Schema defaults require an explicit historical database conversion")
    empty_columns = [(item["table"], item["column"]) for item in defaults if item["kind"] == "empty_identifier"]
    target = _tables(artifact["files"][0]["path"], "pinned", artifact["id"] + "-target", engine, workspace, empty_columns)

    if artifact["operation"] == "as_shipped":
        return {"tables": target, "coverage": "all native table rows and cells; unchanged archive bytes"}

    source = _tables(artifact["source"]["files"][0]["path"], "h2_legacy", artifact["id"] + "-source", engine, workspace)

    compared = _relational_defaults(source, target, defaults, artifact["component"])
    result = inspection.compare_tables(source, compared)
    result["schema_defaults"] = defaults
    return result


def _relational_defaults(source, target, defaults, component):
    compared = dict(target)
    seen = set()
    location = "CHROMOSOME,START,end,CHANGE_LENGTH,VARIANT_TYPE,DBVAR_ID,SOURCE"
    definitions = {
        "HP_ALT_IDS": "ALT_ID,PRIMARY_ID",
        "SV_FREQ": location + ",SOURCE_ID,ALLELE_COUNT,ALLELE_NUMBER",
        "SV_PATH": location + ",RCV_ID,VARIATION_ID,CLIN_SIG,CLIN_REV_STAT",
    }
    for item in defaults:
        signature = tuple(sorted(item.items()))
        if signature in seen:
            raise ValueError("Repeated historical schema default")
        seen.add(signature)
        match item:
            case {"kind": "empty_table", "table": table} if table in definitions:
                if (table == "HP_ALT_IDS") != (component == "phenotype"):
                    raise ValueError("Historical table default belongs to another component")
                if table in source or table not in target or target[table]["rows"] != 0 or target[table]["columns"] != definitions[table]:
                    raise ValueError("An added table does not represent absent historical data: " + table)
                compared.pop(table)
            case {"kind": "empty_identifier", "table": "SV_PATH", "column": "VARIATION_ID"} if component in ("hg19", "hg38"):
                columns = source.get("SV_PATH", {}).get("columns", "").split(",")
                if "ALLELE_ID" not in columns or "VARIATION_ID" in columns:
                    raise ValueError("Empty identifier default does not match the historical source schema")
            case _:
                raise ValueError("Unrecognized historical schema default: " + str(item))
    return compared


def _tables(path, reader, label, engine, workspace, empty_columns=()):
    base = Path(path).as_posix().removesuffix(".mv.db").removesuffix(".h2.db")
    url = "jdbc:h2:file:" + base + ";IFEXISTS=TRUE;ACCESS_MODE_DATA=r;TRACE_LEVEL_FILE=0"

    if reader == "h2_legacy":
        url += ";MV_STORE=FALSE"

    process = java.run(engine, reader, "JdbcDigest", [url, *(table + "." + column for table, column in empty_columns)],
                       workspace, label + "-tables")
    tables = inspection.table_report(process["log"])
    inspection.verify_empty_columns(process["log"], empty_columns, tables)
    return tables


def _matrix(artifact, engine, workspace):
    if artifact["source"]["format"] == "gzip-pair":
        result = java.run(engine, "pinned", "GzipMatrixAudit", [held["path"] for held in artifact["files"]],
                          workspace, artifact["id"] + "-gzip-inspect")

        return {"coverage": "all float bits, matrix dimensions and bijective gene indices; gzip CRCs",
                **inspection.matrix_report(result["log"])}

    result = java.run(engine, "pinned", "MvDigest", [artifact["files"][0]["path"]], workspace, artifact["id"] + "-target-digest")
    target = inspection.matrix_report(result["log"])

    if artifact["operation"] != "as_shipped":
        result = java.run(engine, "h2_legacy", "MvDigest", [artifact["source"]["files"][0]["path"]], workspace, artifact["id"] + "-source-digest")

        if inspection.matrix_report(result["log"]) != target:
            raise ValueError("Network values or gene indices changed")

    return {"coverage": "all float bits and gene indices", **target}


def _transcripts(artifact, engine, workspace):
    dump = workspace["work"] / (artifact["id"] + "-target.dump")
    source_dump = workspace["work"] / (artifact["id"] + "-source-inspection.dump")
    failure = None

    try:
        java.run(engine, "pinned", "DumpTranscripts", [artifact["files"][0]["path"], dump], workspace, artifact["id"] + "-inspect")
        report = inspection.transcript_report(dump)

        if artifact["operation"] == "transcript_rebuild":
            source = artifact["source"]
            reader = "jannovar_" + source["writing_version"]
            java.run(engine, reader, "DumpTranscripts", [source["files"][0]["path"], source_dump],
                     workspace, artifact["id"] + "-source-inspect")
            report.update(inspection.compare_dumps(source_dump, dump))
            report["declared_defaults"] = artifact["declared_defaults"]

        return report

    except BaseException as error:
        failure = error
        raise

    finally:
        files.delete_files((dump, source_dump), failure=failure)


def _store(artifact, engine, workspace):
    arguments = [artifact["files"][0]["path"], artifact["role"]]

    if artifact["operation"] == "clinvar_projection":
        arguments.append(artifact["projected_from"])

    result = java.run(engine, "pinned", "StoreAudit", arguments, workspace, artifact["id"] + "-inspect")

    return inspection.store_report(result["log"])


def _migration(artifact, engine, workspace):
    reading = workspace["work"] / (artifact["id"] + "-legacy.tsv.gz")
    failure = None

    try:
        return _compare_migration(artifact, engine, workspace, reading)

    except BaseException as error:
        failure = error
        raise

    finally:
        files.delete_files((reading,), failure=failure)


def _compare_migration(artifact, engine, workspace, reading):
    # Phase 1: Read the entire source with its historical consumer.
    source = java.run(engine, "legacy", "DecodeLegacyAlleles", [artifact["source"]["files"][0]["path"], "1", "-", reading],
                      workspace, artifact["id"] + "-decode-legacy")
    key_logs = []

    for reader in ("legacy", "pinned"):
        keys = java.run(engine, reader, "DescribeLegacyKeyTable", [], workspace, artifact["id"] + "-keys-" + reader)
        key_logs.append(keys["log"])

    # Phase 2: Derive allowable vocabulary changes from the vendor's own parser.
    statuses = java.run(engine, "pinned", "DescribeReviewStatusParse", [reading], workspace, artifact["id"] + "-review-status")
    migration_log = workspace["reports"] / (artifact["id"] + "-migration-writer.log")
    arguments = java.command(engine, "pinned", "DecodePinnedAlleles", [artifact["files"][0]["path"], "1", "-", "-"], workspace)

    def compare_stream(stream):
        return inspection.allele_comparison(reading, stream, migration_log, *key_logs, statuses["log"])

    result = java.consume_output(arguments, workspace, artifact["id"] + "-decode-pinned", compare_stream)
    target_log = workspace["reports"] / (artifact["id"] + "-decode-pinned.log")
    result["retained_properties"] = inspection.retained_properties(source["log"], target_log, key_logs[0], result)

    # Phase 3: Preserve compact full-coverage evidence and release large readings.
    result["source_reading"] = files.identity(reading)
    result["target_reading"] = "complete gzip stream; no temporary dump"

    return result
