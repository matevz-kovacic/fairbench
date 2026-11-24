"""
Unit: original_benchmarks.lirical.dataset_normalization
Layer: Subsystem
Purpose: Prepare a complete supplied ontology and annotation state.
Contract: No reference knowledge fills historical gaps. This owner releases every
          normalized file when scoring finishes, fails or is interrupted.
"""

import tempfile
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path

from common import files

from .. import acquisition
from . import annotations, ontology


@dataclass
class Snapshot:
    directory: Path
    graph: object
    provenance: dict


@contextmanager
def prepared(reference, datasets, state, reporter):
    root = Path(tempfile.gettempdir()) / "fairbench-original-lirical"

    with acquisition.workspace(root, "snapshot-") as work:
        label = state["id"] if state else "rebuilt_reference"
        reporter.update("measurements", stage="acquire complete state", snapshot=label)
        raw, identity, bound = _inputs(reference, datasets, state)
        reporter.update("measurements", stage="normalization", snapshot=label)

        if any(value > bound for value in ontology.dates(raw["ontology"])):
            raise ValueError("Ontology header postdates its planned state")

        graph, ontology_report = ontology.read(raw["ontology"], work / "hp.obo", bound)
        annotation_report = annotations.write(raw["annotations"], graph, work / "phenotype.hpoa", legacy=state is not None)
        provenance = {"arm": "historical" if state else "rebuilt_reference", "identity": identity,
                      "ontology": ontology_report, "annotations": annotation_report,
                      "normalized_sha256": {name: files.digest(work / name) for name in ("hp.obo", "phenotype.hpoa")}}

        yield Snapshot(work, graph, provenance)


def _inputs(reference, datasets, state):
    if state:
        raw = acquisition.historical_inputs(state["components"], datasets.directory / "downloads")

        return raw, state, state["components"]["ontology"]["date"]

    specification = files.read_json(reference.manifest)
    paths = specification["paths"]

    return {"ontology": Path(paths["hp.obo"]).read_bytes(), "annotations": Path(paths["phenotype.hpoa"]).read_bytes()}, specification, specification["date"]
