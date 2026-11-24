"""Explicit software validation through independent, complete native traversal."""

import re

from common import files
from .. import operations
from ..dataset_normalization import associations


def inspect(snapshot, acquired, engine, directory, memory_gb):
    for name in ("hp.json", "phenotype.hpoa"):
        if files.digest(acquired[name]) != files.digest(snapshot.directory / name):
            raise ValueError("Historical ontology or phenotype annotations changed")

    with operations.workspace(directory, "inspection-") as work:
        exported = work / "associations.tsv"
        text = operations.execute(["java", "-Xmx" + str(memory_gb) + "g", "-cp", engine.classpath, "Inspect",
                                   snapshot.directory, snapshot.variants, snapshot.clinvar, exported],
                                  work / "inspection.log", timeout=24 * 3600)
        original, excluded = associations.read(acquired["genes_to_disease.txt"])
        native = {tuple(line.split("\t")) for line in exported.read_text(encoding="utf-8").splitlines()}

        if native != original:
            raise ValueError("LIRICAL loaded different historical associations: missing=" + str(len(original - native))
                             + ", added=" + str(len(native - original)))

        stores = re.findall(r"^STORE\t(alleles|clinvar)\t([0-9]+)\t([0-9a-f]{64})$", text, re.MULTILINE)
        models = re.findall(r"^MODELS\t([0-9]+)\t([0-9]+)\t([0-9]+)$", text, re.MULTILINE)
        transcripts = re.findall(r"^TRANSCRIPTS\t([^\t]+)\t([0-9]+)$", text, re.MULTILINE)

        if (text.splitlines().count("INSPECTION_COMPLETE") != 1 or len(stores) != 2
                or {item[0] for item in stores} != {"alleles", "clinvar"} or len(models) != 1
                or {item[0] for item in transcripts} != set(engine.transcripts) or len(transcripts) != 6):
            raise ValueError("LIRICAL native inspection did not complete every resource")

        return {"status": "passed", "associations": len(native), "excluded_non_omim_rows": excluded,
                "disease_models": int(models[0][0]), "annotations": int(models[0][1]), "absent_annotations": int(models[0][2]),
                "stores": {name: {"records": int(count), "sha256": checksum} for name, count, checksum in stores},
                "transcripts": {name: int(count) for name, count in transcripts}}
