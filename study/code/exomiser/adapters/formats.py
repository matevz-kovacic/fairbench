"""
Unit: exomiser.adapters.formats
Layer: Adapter
Purpose: Identify native artifact roles and actual on-disk format families.
Contract: Inspect bytes, not release dates. Require a complete consumer set and
          exact matrix/index pairing. Reject unknown formats before conversion.
"""

import gzip
import re
from pathlib import Path


def describe(directory, extraction, component):
    artifacts = []
    members = extraction["files"]
    index_files = [name for name in members if "rw_string" in name and "id2index" in name]

    for relative, identity in members.items():
        path = directory / relative
        name = path.name

        if relative in index_files:
            continue

        role, family, metadata = _classify(path)
        held = [{"path": str(path), "name": name, **identity}]

        if family == "gzip-pair":
            companion = name.removesuffix(".gz") + "_id2index.gz"
            matching = [item for item in index_files if Path(item).name == companion]

            if len(matching) != 1:
                raise ValueError("Gzip network matrix lacks its unique gene-index companion")

            item = matching[0]
            held.append({"path": str(directory / item), "name": companion, **members[item]})

        artifacts.append({"id": component["component"] + "-" + component["release"] + "-" + name,
                          "component": component["component"], "release": component["release"],
                          "role": role, "format": family, "files": held, **metadata})

    roles = [item["role"] for item in artifacts]
    needed = ("relational", "network") if component["component"] == "phenotype" else ("relational", "variants", "transcripts")

    if any(role not in roles for role in needed):
        raise ValueError({"code": "native_resource_missing", "context": {"component": component["component"], "roles": roles}})

    if component["component"] != "phenotype":
        typed = any(item["format"] == "exomiser-typed" and item["role"] == "variants" for item in artifacts)

        if typed and "clinvar" not in roles:
            raise ValueError("Typed variant package lacks its native ClinVar store")

    return artifacts


def _classify(path):
    name = path.name

    with path.open("rb") as stream:
        header = stream.read(4096)

    if name.endswith(".h2.db"):
        if not header.startswith(b"-- H2"):
            raise ValueError("Unrecognized PageStore header: " + name)

        return "relational", "h2-pagestore", {}

    if name.endswith(".ser"):
        return _transcripts(path, header)

    if "rw_string" in name and name.endswith(".gz"):
        if not header.startswith(b"\x1f\x8b"):
            raise ValueError("Network matrix is not gzip")

        return "network", "gzip-pair", {}

    if name.endswith((".mv", ".mv.db")):
        found = re.search(rb"(?:^|,)format:([0-9a-f]+)(?:,|\n)", header)

        if found is None:
            raise ValueError("MVStore header has no recognized format: " + name)

        version = int(found[1], 16)

        if version not in (1, 3):
            raise ValueError("Unsupported MVStore version: " + str(version))

        if "rw_string" in name:
            return "network", "h2-mvstore-" + str(version), {}

        if "_variants." in name:
            return "variants", "exomiser-legacy" if version == 1 else "exomiser-typed", {}

        if "_clinvar." in name and version == 3:
            return "clinvar", "exomiser-typed", {}

        if version == 3 and ("_genome." in name or "_phenotype." in name):
            return "relational", "h2-mvstore-3", {}

        raise ValueError("Unrecognized MVStore consumer: " + name)

    if name == "hp.obo" or name.endswith(("_clinvar_whitelist.tsv.gz", ".tbi")):
        return "support", "as-shipped", {}

    raise ValueError("Unknown native artifact: " + name)


def _transcripts(path, header):
    if header[:4] == b"JTPB":
        return "transcripts", "jannovar-compatible", {"container": "JTPB"}

    if header[:4] != b"JVDB":
        raise ValueError("Unknown transcript container")

    with path.open("rb") as stream:
        stream.read(4)

        with gzip.GzipFile(fileobj=stream) as inner:
            beginning = inner.read(256)

    match = re.search(rb"0\.(\d+)(?:-SNAPSHOT)?", beginning)

    if match is None:
        raise ValueError("Serialized transcripts do not name their writing version")

    version = "0." + match[1].decode()
    family = "jannovar-legacy" if int(match[1]) < 33 else "jannovar-compatible"

    return "transcripts", family, {"container": "JVDB", "writing_version": version}
