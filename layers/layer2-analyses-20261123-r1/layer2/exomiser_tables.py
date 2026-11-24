"""Layer 2, server step of Analysis C: association tables of the ORIGINAL Exomiser phenotype databases.

For every phenotype component the temporal run consumed, three tables of the
original database - DISEASE, DISEASE_HP and ENTREZ2SYM - are written out as
text, together with the database's own column listing. They give the
snapshot-level status of a gene in a release (is a disease with phenotype
terms linked to the gene in that database?) independently of the engine's
model loader, whose export the temporal run already holds
(native-human-profiles.tsv). Nothing is interpreted here: the tables are
copied out row for row and classified later, on the workstation.

Everything is read-only:
  --runs        the temporal run's result directory of the Exomiser arm, for
                the engine version and the frozen identities of the Java
                libraries
  --components  the component job's export receipts, for the SHA-256 that job
                recorded for each database
  --originals   the databases and the Java libraries that job kept
  --reader      ReadOnlySql.java of the temporal run's source tree, unchanged
It scores nothing and converts nothing, needs no network, and writes only
below --output. Every database is hashed and must equal its recorded SHA-256
before it is opened; the libraries must equal the frozen identities.
"""
import argparse
import csv
import hashlib
import json
import re
import subprocess
import sys
import tempfile
import zipfile
from datetime import datetime, timezone
from pathlib import Path

TABLES = ("DISEASE", "DISEASE_HP", "ENTREZ2SYM")
SCHEMA_QUERY = ("SELECT TABLE_SCHEMA, TABLE_NAME, COLUMN_NAME, ORDINAL_POSITION FROM INFORMATION_SCHEMA.COLUMNS "
                "WHERE TABLE_SCHEMA <> 'INFORMATION_SCHEMA' ORDER BY TABLE_SCHEMA, TABLE_NAME, ORDINAL_POSITION")
ROWS = re.compile(r"^READ_ONLY_ROWS\t(\d+)$", re.M)
IDENTIFIER = re.compile(r"[A-Za-z_][A-Za-z0-9_]*\Z")


def require(condition, message):
    if not condition:
        raise ValueError(message)


def sha(path):
    digest = hashlib.sha256()
    with Path(path).open("rb") as stream:
        for block in iter(lambda: stream.read(1 << 22), b""):
            digest.update(block)
    return digest.hexdigest()


def now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def write_json(path, value):
    Path(path).write_text(json.dumps(value, indent=2, sort_keys=True) + "\n", encoding="utf-8", newline="\n")


def frozen_runtime(runs):
    """The engine version and the library identities the temporal run froze for its Exomiser arm."""
    roots = list((Path(runs) / "exomiser").glob("*/results.sqlite"))
    require(len(roots) == 1, "Ambiguous or missing Exomiser result directory")
    directory = roots[0].parent
    manifest = json.loads((directory / "manifest.json").read_text(encoding="utf-8"))
    frozen = manifest["freeze"]["provenance"]
    with zipfile.ZipFile(directory / "evidence" / "engine.zip") as archive:
        raw = archive.read("engine.json")
    require(hashlib.sha256(raw).hexdigest() == frozen["engine"]["sha256"], "Engine evidence differs from the temporal run's freeze")
    return json.loads(raw)["version"], frozen["runtime"], sha(directory / "manifest.json")


def libraries(originals, version, frozen):
    """The two class paths the component job used, from the libraries it kept, checked against the frozen identities."""
    root = Path(originals) / "runtime" / "runtime"
    legacy = root / "downloads" / "h2-1.4.200.jar"
    pinned = root / ("exomiser-" + version) / ("exomiser-cli-" + version) / "lib"
    require(legacy.is_file() and pinned.is_dir(), "The component job's Java libraries are not where it left them")
    found = {"h2_legacy": {legacy.name: sha(legacy)}, "pinned": {path.name: sha(path) for path in sorted(pinned.glob("*.jar"))}}
    for name in found:
        require(found[name] == frozen["dependencies"][name], "Java libraries differ from the temporal run's frozen identities: " + name)
    paths = {"pinned_h2_legacy": ":".join([str(legacy), *(str(path) for path in sorted(pinned.glob("*.jar")) if not path.name.startswith("h2-"))]),
             "pinned": str(pinned / "*")}
    return paths, found


def select(reader, classpath, database, output, query, log):
    """One read-only SELECT through the tree's reader; returns the number of rows it reports."""
    with tempfile.NamedTemporaryFile("w", suffix=".sql", encoding="utf-8", delete=False) as stream:
        stream.write(query)
        name = stream.name
    command = ["java", "-Xmx6g", "-cp", classpath, str(reader), str(database), str(output), name]
    with Path(log).open("wb") as stream:
        subprocess.run(command, stdout=stream, stderr=subprocess.STDOUT, check=True, timeout=7200)
    Path(name).unlink()
    found = ROWS.findall(Path(log).read_text(encoding="utf-8", errors="replace"))
    require(len(found) == 1, "The reader did not report its row count: " + str(log))
    with Path(output).open(encoding="utf-8", newline="") as stream:
        lines = sum(1 for _ in stream)
    require(lines == int(found[0]) + 1, "Row count and written lines differ: " + str(output))
    return int(found[0])


def export(resource, originals, reader, classpaths, output):
    component = resource["component"]
    member = Path(resource["member"]).name
    database = Path(originals) / "native" / component / member
    require(database.is_file(), "Missing original database: " + str(database))
    require(database.stat().st_size == resource["member_bytes"], "Unexpected size of " + str(database))
    require(sha(database) == resource["member_sha256"], "The database is not the one the component job recorded: " + component)
    kind = "pinned_h2_legacy" if member.endswith(".h2.db") else "pinned"
    folder = Path(output) / component
    folder.mkdir(parents=True, exist_ok=False)
    schema_rows = select(reader, classpaths[kind], database, folder / "columns.tsv", SCHEMA_QUERY, folder / "columns.log")
    columns = {}
    with (folder / "columns.tsv").open(encoding="utf-8", newline="") as stream:
        for row in csv.DictReader(stream, delimiter="\t"):
            columns.setdefault((row["TABLE_SCHEMA"], row["TABLE_NAME"]), []).append((int(row["ORDINAL_POSITION"]), row["COLUMN_NAME"]))
    outputs, queries = {"columns.tsv": {"sha256": sha(folder / "columns.tsv"), "rows": schema_rows}}, {"columns": SCHEMA_QUERY}
    for table in TABLES:
        holders = sorted(key for key in columns if key[1].upper() == table)
        require(len(holders) == 1, "Table %s is absent or ambiguous in %s: %s" % (table, component, holders))
        schema, name = holders[0]
        names = [column for _, column in sorted(columns[holders[0]])]
        require(all(IDENTIFIER.fullmatch(text) for text in (schema, name, *names)), "Unexpected identifier in " + component)
        query = "SELECT %s FROM \"%s\".\"%s\" ORDER BY %s" % (
            ", ".join('"%s"' % column for column in names), schema, name, ", ".join(str(index + 1) for index in range(len(names))))
        target = folder / (table + ".tsv")
        rows = select(reader, classpaths[kind], database, target, query, folder / (table + ".log"))
        outputs[target.name] = {"sha256": sha(target), "rows": rows, "schema": schema, "columns": names}
        queries[table] = query
    receipt = {"status": "passed", "component": component, "resource": resource, "database_sha256_checked_before_reading": True,
               "class_path": kind, "queries": queries, "outputs": outputs, "exported_utc": now()}
    write_json(folder / "export.json", receipt)
    print("%s: %s" % (component, ", ".join("%s %d rows" % (name, outputs[name + ".tsv"]["rows"]) for name in TABLES)), flush=True)
    return receipt


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--runs", type=Path, default=Path("/runs"))
    parser.add_argument("--components", type=Path, default=Path("/components/exomiser/resources"))
    parser.add_argument("--originals", type=Path, default=Path("/originals"))
    parser.add_argument("--reader", type=Path, default=Path("/tree/ReadOnlySql.java"))
    parser.add_argument("--output", type=Path, default=Path("/output"))
    parser.add_argument("--only", action="append", help="Bounded trial: only these components. Marked as such in the record.")
    arguments = parser.parse_args(argv)
    version, frozen, manifest = frozen_runtime(arguments.runs)
    classpaths, found = libraries(arguments.originals, version, frozen)
    receipts = {}
    for path in sorted(arguments.components.glob("*_phenotype/export.json")):
        held = json.loads(path.read_text(encoding="utf-8"))
        require(held["status"] == "passed", "The component job's export did not pass: " + str(path))
        receipts[held["identity"]["resource"]["component"]] = held["identity"]["resource"]
    require(receipts, "No export receipt of the component job found")
    selected = sorted(receipts) if not arguments.only else sorted(set(arguments.only))
    require(set(selected) <= set(receipts), "Unknown component selected")
    version_text = subprocess.run(["java", "-version"], capture_output=True, text=True, check=True)
    done = [export(receipts[component], arguments.originals, arguments.reader, classpaths, arguments.output) for component in selected]
    record = {"status": "passed", "scope": "all components the temporal run consumed" if not arguments.only else "BOUNDED TRIAL - not the export",
              "components": [item["component"] for item in done], "components_known": sorted(receipts),
              "tables": list(TABLES), "reader_sha256": sha(arguments.reader), "program_sha256": sha(Path(__file__)),
              "temporal_run_exomiser_manifest_sha256": manifest, "engine_version": version,
              "libraries": {name: hashlib.sha256(json.dumps(files, sort_keys=True).encode()).hexdigest() for name, files in found.items()},
              "java": (version_text.stderr + version_text.stdout).strip(),
              "outputs": {item["component"]: {name: entry["sha256"] for name, entry in item["outputs"].items()} for item in done},
              "completed_utc": now(),
              "interpretation": "Row-for-row copies of three tables of each original database. No classification is made here."}
    write_json(arguments.output / "verification.json", record)
    print(json.dumps({"status": record["status"], "scope": record["scope"], "components": len(done)}))
    return 0


if __name__ == "__main__":
    sys.exit(main())
