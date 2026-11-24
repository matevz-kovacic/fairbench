"""Keep shared inputs and results; release only Phen2Disease-owned resources."""

from pathlib import Path

from common import evidence, files
from measurements import storage

from . import dataset_intervals, engine


OWNERS = {"engine": engine, "datasets": dataset_intervals}
SHARED = ("patients", "patient_references", "prepared_patients")


def prepare(resources, directory, data_root):
    directory = Path(directory).resolve()
    plans = {}

    for name, owner in OWNERS.items():
        plan = owner.cleanup_plan(resources[name])
        _validate(plan, directory, data_root)
        plans[name] = plan

    shared = resources["common"]
    manifests = {"patients": shared.sources.manifest, "patient_references": shared.references.manifest,
                 "prepared_patients": shared.patients.manifest}
    manifests.update({name: plan["manifest"] for name, plan in plans.items()})
    provenance = {name: {"identity": files.identity(path), "record": files.read_json(path)}
                  for name, path in manifests.items()}

    for name in OWNERS:
        provenance[name]["evidence_archive"] = evidence.preserve(manifests[name], directory / "evidence" / (name + ".zip"))

    files.write_json(directory / "provenance.json", provenance)
    files.write_json(directory / "finalization.json", {"schema": 2, "plans": plans, "retained": list(SHARED),
                                                       "released": [], "complete": False})


def run(results, data_root, reporter):
    storage.verify_complete(results)
    path = results.directory / "finalization.json"
    record = files.read_json(path)

    if (record.get("schema") != 2 or set(record["plans"]) != set(OWNERS)
            or record.get("retained") != list(SHARED)):
        raise ValueError("Finalization must release only Phen2Disease subsystems and retain shared inputs")

    for plan in record["plans"].values():
        _validate(plan, results.directory, data_root)

    for name, owner in OWNERS.items():
        if name in record["released"]:
            continue

        reporter.update("finalization", stage=name, completed=len(record["released"]), total=len(OWNERS))
        owner.finalize(record["plans"][name], Path(data_root).resolve() / "phen2disease")
        record["released"].append(name)
        files.write_json(path, record)

    record["complete"] = True
    files.write_json(path, record)


def _validate(plan, results, data_root):
    root = Path(data_root).resolve() / "phen2disease"

    for value in plan["directories"]:
        directory = Path(value)

        if (not directory.is_absolute() or directory.resolve() != directory or directory == root
                or not directory.is_relative_to(root) or results.is_relative_to(directory)
                or directory.is_relative_to(results)):
            raise ValueError("Finalization target must be inside Phen2Disease data and separate from results: " + value)
