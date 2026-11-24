"""Resume a frozen temporal experiment without repeating completed patients.

The original implementation archive remains intact. Only scheduling, checkpoint
publication and entry points may change; scientific sources and record scoring
must match. Legacy JSONL adoption is explicitly recorded, not presented as a
checksum that existed before adoption. New batches have atomic checkpoints.
"""

import ast
import hashlib
import json
from pathlib import Path
import re
import zipfile

from common import files

from .. import provenance


ROOT = Path(__file__).resolve().parents[3]
PREFIX = "original_benchmarks/exomiser/"
OPERATIONS = {PREFIX + name for name in (
    "cli.py", "coordinator.py", "fairbench/coordinator.py", "fairbench/execution.py",
    "fairbench/recovery.py", "fairbench/measurement.py")}

# Reviewed transport-only repair, 2026-11-05. The exact old/new source pairs
# retain archive pins, exact-range validation and whole-entity checksums.
# Do not exempt these modules wholesale: a different edit must still fail closed.
TRANSPORT_REPAIRS = {
    PREFIX + "network.py": (
        "a8adb77fc79f19d9bbdbaa35235661c7f9f1935fa57887c6952b7c50ab75b95f",
        "15a712d37763180cbf51f3917ff9d90e56cc84103bd963d73f5af640c01aa5aa"),
    PREFIX + "transfers.py": (
        "40e825a2f3fb13a4230dc83ded246525081f551c1185b65dab50154277fd6699",
        "ab25a8c970042888e6be03b7e0e2bcac0b32e803dbb9b3ea65fefe26d5de832d"),
}


def prepare(settings, study, original, plan):
    # Phase 1: Verify the frozen experiment before changing any saved result.
    directory = study.directory
    records, origin = read(settings, directory, original, plan)

    # Phase 2: Preserve the exact prior bytes and the implementation of this continuation.
    history = directory / "continuations"
    history.mkdir(exist_ok=True)
    attempt = history / f"{len(list(history.iterdir())) + 1:04d}"
    attempt.mkdir(exist_ok=False)
    source = directory / ("checkpoint.json" if origin == "atomic_checkpoint" else "measurements.jsonl")
    files.copy_atomic(source, attempt / source.name)
    implementation = provenance.freeze(attempt)
    files.write_json(attempt / "receipt.json", {
        "source": origin, "source_sha256": files.digest(source), "reused_cases": len(records),
        "plan_sha256": files.digest(directory / "plan.json"),
        "invocation_sha256": files.digest(directory / "invocation.json"),
        "implementation_archive": implementation,
        "accepted_transport_repairs": _implementation(directory / "implementation.zip"),
        "legacy_limit": ("Existing JSONL had no batch checksum. Adoption verifies its frozen plan, original evidence, "
                         "scientific implementation, state receipts and record invariants; it does not retroactively "
                         "authenticate the historical ranks.") if origin == "legacy_jsonl" else None,
    })

    # Phase 3: Invalidate aggregate completion only after recovery has been accepted.
    files.delete_files([directory / name for name in ("complete.json", "summary.json", "report.html", "manifest.json")])
    files.remove_tree(directory / "publication", root=directory)
    save(directory, records)
    study.reporter.update("initialization", stage=f"verified continuation: {len(records)} saved patients")

    return records


def read(settings, directory, original, plan):
    """Read-only recovery validation, also usable before launching a study."""
    invocation = files.read_json(directory / "invocation.json")

    if files.read_json(directory / "plan.json") != plan:
        raise ValueError("Cannot resume: the patient selection or temporal plan changed")

    expected = {
        "study_id": settings.study_id, "study_date": settings.study_date.isoformat(),
        "patient_ids": list(settings.patient_ids) if settings.patient_ids is not None else None,
        "dry_run": settings.dry_run, "deep_inspection": settings.deep_inspection,
        "catalogue": files.read_json(settings.catalogue),
        "original_complete_sha256": original["complete_sha256"],
        "original_evidence_sha256": original["evidence_sha256"],
        "original_comparisons_sha256": original["comparison_sha256"],
        "original_implementation": original["original_implementation"],
    }

    for key, value in expected.items():
        if invocation.get(key) != value:
            raise ValueError("Cannot resume: original evidence or configuration changed: " + key)

    archive = directory / "implementation.zip"

    if files.digest(archive) != invocation["implementation_archive"]["sha256"]:
        raise ValueError("Cannot resume: the frozen implementation archive changed")

    _implementation(archive)
    records, origin = _load(directory)
    _validate(records, plan)
    _sources(directory, records, plan, settings.deep_inspection)

    return records, origin


def save(directory, records):
    """Commit rows and their experiment identity in one atomic replacement."""
    files.write_json(directory / "checkpoint.json", {
        "schema": 1, "plan_sha256": files.digest(directory / "plan.json"),
        "invocation_sha256": files.digest(directory / "invocation.json"),
        "records_sha256": _digest(records), "records": records,
    })


def _load(directory):
    checkpoint = directory / "checkpoint.json"

    if checkpoint.exists():
        saved = files.read_json(checkpoint)

        if (saved.get("schema") != 1 or saved.get("records_sha256") != _digest(saved.get("records"))
                or saved.get("plan_sha256") != files.digest(directory / "plan.json")
                or saved.get("invocation_sha256") != files.digest(directory / "invocation.json")):
            raise ValueError("Cannot resume: checkpoint content or experiment identity changed")

        records, origin = saved["records"], "atomic_checkpoint"

    else:
        records = [json.loads(line) for line in (directory / "measurements.jsonl").read_text(encoding="utf-8").splitlines() if line]
        origin = "legacy_jsonl"

    if not isinstance(records, list):
        raise ValueError("Cannot resume: saved measurements must be a list")

    for state in {row["snapshot_id"] for row in records}:
        if Path(state).name != state or "\\" in state or ":" in state:
            raise ValueError("Cannot resume: unsafe snapshot identifier")

        evidence = directory / "states" / state

        for name in ("acquisition.json", "normalization.json", "inspection.json"):
            if not (evidence / name).is_file():
                raise ValueError("Cannot resume: missing historical source evidence: " + state + "/" + name)

    return records, origin


def _validate(records, plan):
    jobs = {job["patient"]["patient_id"]: job for job in plan["jobs"]}
    seen = set()

    for row in records:
        identifier = row["patient_id"]

        if identifier in seen or identifier not in jobs:
            raise ValueError("Cannot resume: duplicate or unscheduled patient: " + identifier)

        seen.add(identifier)
        job = jobs[identifier]
        case, original, state = job["patient"], job["original"], job["state"]
        expected = {
            "input_sha256": case["input_sha256"], "causal_genes": case["genes"],
            "publication_lower": job["publication_lower"], "publication_upper": job["publication_upper"],
            "snapshot_id": state["id"], "phenotype_release": state["phenotype"]["release"],
            "hg19_release": state["genome"]["release"],
            "phenotype_available_by": state["phenotype"]["available_by"],
            "hg19_available_by": state["genome"]["available_by"],
            "original_rank": original["published_rank"], "replayed_original_rank": original["native_rank"],
            "original_candidates": original["published_candidates"],
            "original_output_sha256": original["native_output_sha256"],
            "scoring": "original_pheval_round_4_decimals_worst_tie_gene_identifier_or_symbol",
        }

        for key, value in expected.items():
            if row.get(key) != value:
                raise ValueError("Cannot resume: saved measurement differs from the plan: " + identifier + "/" + key)

        rank, count = row["fairbench_rank"], row["fairbench_candidates"]

        if (type(count) is not int or count < 0 or (rank is not None and (type(rank) is not int or not 1 <= rank <= count))
                or row["fairbench_causal_gene_absent"] is not (rank is None)
                or re.fullmatch(r"[0-9a-f]{64}", str(row["native_output_sha256"])) is None):
            raise ValueError("Cannot resume: invalid saved rank evidence: " + identifier)


def _sources(directory, records, plan, inspected):
    states = {job["state"]["id"]: job["state"] for job in plan["jobs"]}

    for identifier in {row["snapshot_id"] for row in records}:
        evidence = directory / "states" / identifier

        for name in ("acquisition.json", "normalization.json"):
            if files.read_json(evidence / name).get("interval") != states[identifier]:
                raise ValueError("Cannot resume: historical source evidence differs from the plan: " + identifier)

        status = files.read_json(evidence / "inspection.json").get("status")

        if status not in (("passed",) if inspected else ("passed", "not_run")):
            raise ValueError("Cannot resume: historical inspection policy differs: " + identifier)


def _implementation(path):
    """Compare scientific source inventories as well as bytes; no missing-tree loophole."""
    with zipfile.ZipFile(path) as archive:
        previous = {name: archive.read(name) for name in archive.namelist() if _scientific(name)}
        current = {path.relative_to(ROOT).as_posix(): path.read_bytes()
                   for package in ("original_benchmarks/exomiser", "common", "configs", "patients", "exomiser")
                   for path in (ROOT / package).rglob("*") if path.is_file() and _scientific(path.relative_to(ROOT).as_posix())}
        current.update({path.relative_to(ROOT).as_posix(): path.read_bytes()
                        for path in (ROOT / "original_benchmarks").glob("*.py") if _scientific(path.relative_to(ROOT).as_posix())})
        compose = ROOT / "original_benchmarks/compose.yaml"

        if compose.is_file():
            current[compose.relative_to(ROOT).as_posix()] = compose.read_bytes()

        if not previous or previous.keys() != current.keys():
            raise ValueError("Cannot resume: scientific source inventory changed")

        accepted = []

        for name in previous:
            if previous[name] != current[name]:
                pair = (hashlib.sha256(previous[name]).hexdigest(), hashlib.sha256(current[name]).hexdigest())

                if TRANSPORT_REPAIRS.get(name) == pair:
                    accepted.append({"path": name, "previous_sha256": pair[0], "current_sha256": pair[1]})
                    continue

                raise ValueError("Cannot resume: scientific implementation changed: " + name)

        name = PREFIX + "fairbench/measurement.py"
        old = _record(archive.read(name).decode("utf-8"))
        new = _record((ROOT / name).read_text(encoding="utf-8"))

        if old != new:
            raise ValueError("Cannot resume: temporal record scoring changed")

        return accepted


def _scientific(name):
    from common.fingerprints import scientific
    return name not in OPERATIONS and scientific(name)


def _record(source):
    return ast.dump(next(node for node in ast.parse(source).body if isinstance(node, ast.FunctionDef) and node.name == "record"))


def _digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
