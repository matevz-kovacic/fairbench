"""Freeze dated component evidence and construct LIRICAL's own snapshot timeline."""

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
            raise ValueError("Dataset resource catalogue changed")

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

    hpo, omitted = catalogue.hpo_releases(releases, study_date)
    intervals = catalogue.build(hpo, resources["genomes"], study_date)

    if not intervals:
        raise ValueError("No complete compatible LIRICAL snapshots exist before the study date")

    record = {"schema": 1, "study_date": study_date.isoformat(), "resources": resources,
              "intervals": intervals, "omitted_hpo_releases": omitted,
              "coverage": "Native Exomiser genome format (2406 onward), with complete dated HPO releases. Earlier format conversion is not implemented.",
              "evidence": [files.identity(path) for path in sorted((directory / "evidence").glob("*.json"))]}
    files.write_json(manifest, record)

    return Datasets(directory, manifest, tuple(intervals))


def cleanup_plan(handle):
    return {"directories": [str(handle.directory)], "manifest": str(handle.manifest)}


def finalize(plan, data_root):
    for directory in plan["directories"]:
        files.remove_tree(directory, root=data_root)
