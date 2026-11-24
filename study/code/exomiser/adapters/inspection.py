"""
Unit: exomiser.adapters.inspection
Layer: Adapter
Purpose: Verify staged identities and parse native inspection evidence.
Contract: Read-only resource access; stream compressed complete allele readings.
          Reject absent completion markers and undeclared semantic differences.
"""

import gzip
import hashlib
import json
import re
from pathlib import Path

from ..dataset_inspection import migration_certificate


def verify_files(original, normalized):
    source_ids = {artifact["id"] for artifact in original["artifacts"]}
    covered = {artifact["source"]["id"] for artifact in normalized["artifacts"]}

    if source_ids != covered:
        raise ValueError("Normalization omitted or introduced a source artifact")

    checked = {}

    for artifact in normalized["artifacts"]:
        for held in artifact["source"]["files"] + artifact["files"]:
            path = Path(held["path"])

            if str(path) not in checked:
                checked[str(path)] = _hash(path)

            if checked[str(path)] != held["sha256"] or path.stat().st_size != held["bytes"]:
                raise ValueError({"code": "resource_identity_changed", "context": {"path": str(path)}})

        if artifact["operation"] == "as_shipped":
            before = [(item["name"], item["sha256"]) for item in artifact["source"]["files"]]
            after = [(item["name"], item["sha256"]) for item in artifact["files"]]

            if before != after:
                raise ValueError("An unchanged artifact does not match its source")

    return {"files": len(checked), "sha256_verified": True}


def table_report(log):
    tables = {}
    text = Path(log).read_text(encoding="utf-8")

    for line in text.splitlines():
        if line.startswith("TABLE\t"):
            _, name, count, digest, columns, types = line.split("\t")

            if name in tables:
                raise ValueError("SQL-table inspection repeats a table")

            tables[name] = {"rows": int(count), "digest": digest, "columns": columns, "types": types}

    completions = re.findall(r"^COMPLETE\t(\d+)$", text, re.MULTILINE)

    if completions != [str(len(tables))] or not tables:
        raise ValueError("No complete SQL-table inspection was produced")

    return tables


def compare_tables(left, right):
    if left.keys() != right.keys():
        raise ValueError("Relational table sets differ")

    for table in left:
        for field in ("rows", "digest", "columns"):
            if left[table][field] != right[table][field]:
                raise ValueError({"code": "relational_content_changed", "context": {"table": table, "field": field}})

    return {"source": left, "target": right, "coverage": "every row and cell",
            "canonicalization": "Length-prefixed UTF-8/bytes, distinct nulls, CHAR right-trim, SHA-256 multiset sum and squared sum."}


def verify_empty_columns(log, requested, tables):
    text = Path(log).read_text(encoding="utf-8")
    rows = re.findall(r"^EMPTY_COLUMN\t([^\t\r\n]+)\t([^\t\r\n]+)\t(\d+)$", text, re.MULTILINE)
    expected = {(table, column, str(tables[table]["rows"])) for table, column in requested}
    if len(rows) != len(expected) or set(rows) != expected:
        raise ValueError("Declared empty identifiers were not inspected completely")


def matrix_report(log):
    text = Path(log).read_text(encoding="utf-8")
    match = re.search(r"columns=(\d+) floats=(\d+) index=(\d+) bitDigest=([0-9a-f]{64})", text)

    if match is None or int(match[1]) == 0 or int(match[3]) == 0:
        raise ValueError("No complete nonempty network matrix inspection")

    return {"columns": int(match[1]), "floats": int(match[2]), "index": int(match[3]), "sha256": match[4]}


def gzip_pair(artifact):
    readings = []

    for held in artifact["files"]:
        checksum = hashlib.sha256()
        size = 0

        with gzip.open(held["path"], "rb") as stream:
            for block in iter(lambda: stream.read(4 * 2**20), b""):
                checksum.update(block)
                size += len(block)

        if size == 0:
            raise ValueError("Empty gzip matrix or gene index")

        readings.append({"name": held["name"], "decoded_bytes": size, "sha256": checksum.hexdigest()})

    return {"coverage": "complete gzip streams and CRC; native matrix loader also exercised", "files": readings}


def store_report(log):
    text = Path(log).read_text(encoding="utf-8")
    match = re.search(r"COMPLETE\t(variants|clinvar)\t(\d+)\t([0-9a-f]{64})", text)

    if match is None:
        raise ValueError("No complete store inspection")

    return {"kind": match[1], "entries": int(match[2]), "sha256": match[3], "coverage": "all entries"}


def compare_dumps(source, target):
    before, after = _hash(source), _hash(target)

    if before != after:
        raise ValueError("Transcript model contents changed during normalization")

    return {"sha256": after, "coverage": "all transcript models, contigs and names"}


def transcript_report(path):
    with Path(path).open(encoding="utf-8") as stream:
        last = ""
        count = 0

        for line in stream:
            last = line
            count += line.startswith("T\t")

    if not last.startswith("# end\t" + str(count) + "\t"):
        raise ValueError("Transcript dump lacks its complete count terminator")

    return {"transcripts": count, "sha256": _hash(path), "coverage": "all transcript models"}


def allele_comparison(legacy, pinned, migration_log, legacy_keys, pinned_keys, review_status):
    legacy_names = _key_table(legacy_keys)
    current_names = _key_table(pinned_keys)
    text = Path(migration_log).read_text(encoding="utf-8")
    complete = re.search(r"COMPLETE: declared (\d+) = exported (\d+) = stored (\d+)", text)

    if complete is None or len(set(complete.groups())) != 1:
        raise ValueError("Migration did not declare full three-way completeness")

    allowed = set(re.findall(r"# no typed .*?\(the vendor's table calls it (\S+),", text))
    retained_line = next((line for line in text.splitlines() if line.startswith("unmapped keys preserved")), None)

    if retained_line is None:
        raise ValueError("Migration did not declare retained legacy keys")

    retained = re.findall(r"([A-Z][A-Z0-9_]*)=", retained_line)
    allowed.update(legacy_names[key] for key in retained if key in legacy_names)
    translations = {}

    for line in Path(review_status).read_text(encoding="utf-8").splitlines():
        cells = line.split("\t")

        if len(cells) == 4:
            translations[cells[0]] = cells[1]

    with gzip.open(legacy, "rt", encoding="utf-8") as left, gzip.open(pinned, "rt", encoding="utf-8") as right:
        findings, count = migration_certificate.compare(left, right, allowed,
            migration_certificate.aliases(legacy_names, current_names), translations)

    if count != int(complete[1]):
        raise ValueError("Independent decoders did not compare the complete migrated store")

    failures = [item.row() for item in findings if item.kind not in migration_certificate.TOLERATED]

    if failures:
        raise ValueError({"code": "allele_semantics_changed", "context": {"findings": failures}})

    return {"coverage": "all alleles independently decoded by both engines", "records": count,
            "declared_differences": [item.row() for item in findings], "retained_legacy_keys": retained}


def _key_table(path):
    result = {}

    for line in Path(path).read_text(encoding="utf-8").splitlines():
        cells = line.split("\t")

        if len(cells) == 3 and cells[2] in ("frequency", "pathogenicity"):
            result[cells[0]] = cells[1]

    if not result:
        raise ValueError("Native legacy-key table is empty")

    return result


def retained_properties(source_log, target_log, legacy_keys, comparison):
    """Check raw values that a native consumer cannot attest to because it ignores them."""
    source = _property_report(source_log, comparison["records"])
    target = _property_report(target_log, comparison["records"])
    names = _key_table(legacy_keys)
    declared_absent = {item["source"] for item in comparison["declared_differences"]
                       if item["kind"] == migration_certificate.DECLARED}
    required = {key for key in source if key not in names or names[key] in declared_absent}
    required.update(comparison["retained_legacy_keys"])
    if not required <= target.keys():
        raise ValueError({"code": "retained_properties_lost", "context": {"keys": sorted(required - target.keys())}})
    for key, fingerprint in target.items():
        if source.get(key) != fingerprint:
            raise ValueError({"code": "retained_properties_changed", "context": {"key": key}})
    return {"coverage": "all retained legacy values, allele identities and raw float bits", "properties": target}


def _property_report(log, records):
    text = Path(log).read_text(encoding="utf-8")
    rows = re.findall(r"^PROPERTY\t([^\t\r\n]+)\t(\d+)\t([0-9a-f]{64})$", text, re.MULTILINE)
    values = {key: {"records": int(count), "sha256": digest} for key, count, digest in rows}
    complete = re.findall(r"^PROPERTIES_COMPLETE\t(\d+)\t(\d+)$", text, re.MULTILINE)
    if len(rows) != len(values) or complete != [(str(records), str(len(values)))]:
        raise ValueError("Legacy-property inspection is incomplete or ambiguous")
    return values


def _hash(path):
    with Path(path).open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()
