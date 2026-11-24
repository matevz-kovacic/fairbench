"""
Unit: original_benchmarks.phen2gene.planning
Layer: Subsystem
Purpose: Freeze all inclusion decisions before looking at performance.
Contract: Use the main study's publication-date and uncertainty policy, with
          evidence-backed corrections for known earlier case reports. Missing
          historical causal genes are not eligibility exclusions.
"""

from common import files
from original_benchmarks import temporal

from .dataset_intervals import select
from .models import Resource
from .patients import dating


def initialize(settings, patients, engine, reference, datasets, study):
    cases = files.read_json(patients.manifest)["cases"]
    states = files.read_json(datasets.manifest)["states"]
    ids = {case["patient_id"] for case in cases}

    if settings.patient_ids and not set(settings.patient_ids) <= ids:
        raise ValueError("Unknown original patient IDs: " + str(set(settings.patient_ids) - ids))

    selected = [case for case in cases if not settings.patient_ids or case["patient_id"] in settings.patient_ids]

    if settings.dry_run and not settings.patient_ids:
        selected = [next(case for case in cases if case["patient_id"] == identifier)
                    for identifier in ("AJHG/PMID28686853_p1", "AJHG/PMID28686853_p2")]

    jobs = [plan(case, states, software_test=settings.dry_run, study_date=settings.study_date) for case in selected]
    manifest = settings.directories.system / "plan" / "manifest.json"
    files.write_json(manifest, {"jobs": jobs, "dry_run": settings.dry_run,
                                "original_input_count": len(cases), "selected_count": len(selected),
                                "eligible_pairs": sum(job["exclusion"] is None for job in jobs),
                                "selection": "All requested original cases; decisions precede scoring"})
    files.write_json(study.directory / "plan.json", files.read_json(manifest))

    return Resource(manifest.parent, manifest)


def plan(case, states, *, software_test=False, study_date=None):
    job = {"patient": case, "exclusion": None, "state": None, "cutoff": None,
           "stratum": "unresolved", "software_test_only": software_test}
    published, basis, exclusion = dating.resolve(case)
    job.update(publication=published, date_basis=basis, exclusion=exclusion)
    job["stratum"] = (case.get("date_review") or {}).get("stratum", "unresolved")

    if not case["terms"]:
        job["exclusion"] = "empty_original_phenotype_input"

    job["exclusion"] = job["exclusion"] or temporal.publication_issue(published)

    if job["exclusion"]:
        return job

    job["cutoff"] = published["lower"]

    if study_date and published["upper"] > study_date.isoformat():
        job["exclusion"] = "publication_after_study_date_or_uncertain"

        return job

    first = select(states, published["lower"])
    last = select(states, published["upper"])

    if first is None:
        job["exclusion"] = "no_complete_prepublication_state"

    elif first["id"] != last["id"]:
        job["exclusion"] = "publication_date_spans_dataset_boundary"

    else:
        job["state"] = first

    return job
