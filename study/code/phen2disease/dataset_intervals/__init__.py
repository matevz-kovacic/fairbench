"""Discover and freeze Phen2Disease's independent ontology and annotation timeline."""

from pathlib import Path

from common import files, http
from ..models import Datasets
from . import catalogue


def initialize(study_date, directory, resources):
    directory = Path(directory) / study_date.isoformat() / "datasets"
    manifest = directory / "manifest.json"

    if manifest.exists():
        record = files.read_json(manifest)

        if record["study_date"] != study_date.isoformat() or record["resources"] != resources:
            raise ValueError("Phen2Disease dataset catalogue changed")

        return Datasets(directory, manifest, tuple(record["intervals"]))

    releases = []

    for page in range(1, 21):
        url = "https://api.github.com/repos/obophenotype/human-phenotype-ontology/releases?per_page=100&page=" + str(page)
        path = http.fetch_page(url, directory / "evidence" / ("hpo-releases-" + str(page) + ".json"))
        rows = files.read_json(path)

        if not isinstance(rows, list):
            raise ValueError("HPO release discovery returned an invalid response")

        releases.extend(rows)

        if len(rows) < 100:
            break

    else:
        raise ValueError("HPO release discovery exceeded its page limit")

    intervals, omitted = catalogue.build(releases, study_date, resources["unsupported_releases"])

    if not intervals:
        raise ValueError("No complete Phen2Disease snapshots exist before the study date")

    files.write_json(manifest, {"schema": 1, "study_date": study_date.isoformat(), "resources": resources,
                               "intervals": intervals, "omitted_releases": omitted,
                               "coverage": "Complete released hp.obo and genes_to_phenotype.txt assets; no reconstructed earlier states.",
                               "assembly": "hg38 selects the shared cohort; Phen2Disease itself is assembly independent.",
                               "evidence": [files.identity(path) for path in sorted((directory / "evidence").glob("*.json"))]})

    return Datasets(directory, manifest, tuple(intervals))


def cleanup_plan(handle):
    return {"directories": [str(handle.directory)], "manifest": str(handle.manifest)}


def finalize(plan, data_root):
    for directory in plan["directories"]:
        files.remove_tree(directory, root=data_root)
