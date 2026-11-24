"""
Unit: original_benchmarks.phen2gene.dataset_normalization
Layer: Subsystem
Purpose: Assemble a complete, dated native generator workspace.
Contract: Fixed executable code, no future database fallback. The context owns
          all extracted files and removes them on success and exceptions.
"""

import gzip
import re
import tempfile
import zipfile
from collections import defaultdict
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path

from common import files

from .. import acquisition


@contextmanager
def prepared(engine, datasets, state, reporter):
    artifacts = files.read_json(engine.manifest)["artifacts"]
    downloads = datasets.directory / "downloads"

    # Native scratch stays on the container filesystem; acquired archives use /data.
    scratch = Path(tempfile.gettempdir()) / "fairbench-original-phen2gene"

    with acquisition.workspace(scratch, "normalized-") as work:
        reporter.update("measurements", stage="normalization", snapshot=state["id"] if state else "rebuilt_reference")
        acquisition.extract_zip(artifacts["generator.zip"]["path"], work,
                                lambda name: _code(name))

        for name, artifact in artifacts.items():
            if name.endswith(".tar.gz"):
                acquisition.extract_perl(artifact["path"], work / "modules")

        database = work / "lib" / "compiled_database"

        if state is None:
            acquisition.extract_zip(artifacts["generator.zip"]["path"], database, _database)

        else:
            spec = state["bundle"]
            with acquisition.consumed(spec, downloads / (spec["commit"] + ".zip")) as bundle:
                acquisition.extract_zip(bundle, database, lambda name: _database(name, replace_profiles=True))

        if state:
            spec = state["profiles"]
            destination = downloads / (spec["sha256"] + (".zip" if spec.get("member") else ".gz"))

            with acquisition.consumed(spec, destination) as profile:
                _projection(profile, spec, database / "DB_COMPILED_HPO_PHENOTYPE_GENE")
            _verify_dates(database, state["available_before"])

        # Every database file is identified once, while this state is assembled.
        identities = {path.name: {"sha256": files.digest(path), "bytes": path.stat().st_size}
                      for path in sorted(database.iterdir()) if path.is_file()}
        provenance = {"state": state, "database_files": identities,
                      "scoring_parameters": "Fixed native 2019 logistic coefficients in every arm",
                      "projection": "Direct archived term/gene pairs, expanded by the native generator"}

        yield work, provenance


def _code(name):
    relative = acquisition.without_root(name)

    if relative and "/" not in relative and relative.endswith(".pl"):
        return relative

    return None


def _database(name, *, replace_profiles=False):
    marker = "/lib/compiled_database/"

    if marker not in name:
        return None

    relative = name.split(marker, 1)[1]

    if replace_profiles and relative == "DB_COMPILED_HPO_PHENOTYPE_GENE":
        return None

    return relative or None


def _projection(path, spec, target):
    if spec.get("member"):
        with zipfile.ZipFile(path) as archive:
            raw = archive.read(spec["member"])
            stamp = "-".join(f"{part:02d}" for part in archive.getinfo(spec["member"]).date_time[:3])

            if stamp > spec["date"]:
                raise ValueError("HPO member is later than its catalogue date")

    else:
        raw = gzip.decompress(Path(path).read_bytes())

    genes, names = defaultdict(set), {}

    for line in raw.decode().splitlines():
        if not line or line.startswith("#"):
            continue

        fields = line.split("\t")

        if len(fields) != 5 or re.fullmatch(r"HP:\d{7}", fields[3]) is None:
            raise ValueError("Unexpected historical HPO projection row")

        _, symbol, _, term, name = fields
        genes[term].add(symbol)
        names[term] = name

    if not genes:
        raise ValueError("Empty historical HPO projection")

    text = "HPO_ID\tHPO_NAME\tGENES\n" + "".join(
        term + "\t" + names[term] + "\t" + ",".join(sorted(genes[term])) + "\n" for term in sorted(genes))
    target.write_text(text, encoding="utf-8", newline="\n")


def _verify_dates(database, available):
    for name in ("hpo.obo", "doid.obo"):
        header = (database / name).read_text(encoding="utf-8").split("[Term]", 1)[0]
        found = re.search(r"^date: (\d{2}:\d{2}:\d{4})", header, re.MULTILINE)

        if found and datetime.strptime(found[1], "%d:%m:%Y").date().isoformat() > available:
            raise ValueError("Ontology header postdates the historical state: " + name)
