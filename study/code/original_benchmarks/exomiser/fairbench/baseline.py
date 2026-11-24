"""Validate the completed original replay and recover its exact patient bytes."""

import hashlib
import json
from pathlib import Path, PurePosixPath
import zipfile

from common import files

from ..models import Resource


def initialize(settings):
    catalogue = files.read_json(settings.catalogue)

    return {**read(settings.directories.results, catalogue), "catalogue": catalogue}


def read(directory, catalogue):
    directory = Path(directory).resolve()
    complete = files.read_json(directory / "complete.json")

    if complete.get("status") != "complete":
        raise ValueError("Fairbench requires a completed original replay")

    for name, key in (("summary.json", "summary_sha256"), ("publication/manifest.json", "publication_manifest_sha256")):
        if files.digest(directory / name) != complete[key]:
            raise ValueError("Original replay evidence changed: " + name)

    manifest = files.read_json(directory / "publication/manifest.json")

    for name in ("evidence.zip", "native-comparisons.jsonl"):
        if files.digest(directory / name) != manifest[name]["sha256"]:
            raise ValueError("Original replay evidence changed: " + name)

    invocation = files.read_json(directory / "invocation.json")

    for key in ("software", "corpus", "released_results", "evaluation", "databases"):
        if invocation["catalogue"][key] != catalogue[key]:
            raise ValueError("Fairbench original-input or software specification differs: " + key)

    if files.digest(directory / "implementation.zip") != invocation["implementation_archive"]["sha256"]:
        raise ValueError("Original implementation archive changed")

    with zipfile.ZipFile(directory / "evidence.zip") as archive:
        patients = json.loads(archive.read("patients/manifest.json"))

    if patients != files.read_json(directory / "patients.json"):
        raise ValueError("Patient metadata differs from the completed evidence archive")

    rows = [json.loads(line) for line in (directory / "native-comparisons.jsonl").read_text(encoding="utf-8").splitlines() if line]
    comparisons = {row["patient_id"]: row for row in rows}
    cases = {case["patient_id"]: case for case in patients["cases"]}

    if len(comparisons) != len(rows) or len(cases) != len(patients["cases"]):
        raise ValueError("Duplicate patient in original evidence")

    for identifier, row in comparisons.items():
        if identifier not in cases or row["input_sha256"] != cases[identifier]["input_sha256"]:
            raise ValueError("Replayed patient identity differs from its original input")

    return {"cases": patients["cases"], "comparisons": comparisons,
            "complete_sha256": files.digest(directory / "complete.json"),
            "evidence_sha256": manifest["evidence.zip"]["sha256"],
            "comparison_sha256": manifest["native-comparisons.jsonl"]["sha256"],
            "software": catalogue["software"], "original_implementation": invocation["implementation_archive"]}


def extract(directory, cases, target):
    """Extract only selected, hash-verified packets; never synthesize patient inputs."""
    target = Path(target)
    inputs = target / "inputs"
    inputs.mkdir(parents=True, exist_ok=True)

    with zipfile.ZipFile(Path(directory) / "evidence.zip") as archive:
        for case in cases:
            name = case["file_name"]

            if PurePosixPath(name).name != name or "\\" in name or ":" in name:
                raise ValueError("Unsafe original patient filename")

            raw = archive.read("patients/inputs/" + name)

            if hashlib.sha256(raw).hexdigest() != case["input_sha256"]:
                raise ValueError("Original patient bytes changed: " + name)

            with files.atomic_file(inputs / name) as temporary:
                temporary.write_bytes(raw)

    return Resource(target, target / "manifest.json")
