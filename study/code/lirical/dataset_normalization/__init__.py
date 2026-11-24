"""Build the native directory from explicit cases, without adding later knowledge."""

from pathlib import Path
from zipfile import ZipFile

from common import files, verification
from .. import archives
from ..models import Snapshot
from . import associations, identifiers


def normalize(interval, acquired, engine, gene_identifiers, directory):
    directory = Path(directory)
    data = directory / "data"
    data.mkdir(parents=True, exist_ok=True)
    provenance = {}

    for name, source in acquired.items():
        identity = verification.identity(source)

        match name:
            case "hp.json" | "phenotype.hpoa":
                files.copy_atomic(source, data / name, expected_sha256=identity["sha256"])
                provenance[name] = {"operation": "unchanged", "source": identity}

            case "genes_to_disease.txt":
                report = associations.convert(source, data / "mim2gene_medgen")
                provenance[name] = {"operation": "dated_omim_mapping", "source": identity, **report}

            case "genome":
                variants, clinvar = _genome(source, interval["genome"]["id"], directory / "genome")
                provenance[name] = {"operation": "unchanged_native_stores", "source": identity}

            case _:
                raise ValueError("Unexpected snapshot component: " + name)

    mapping = identifiers.convert(gene_identifiers, data / "hgnc_complete_set.txt")

    for name, source in engine.transcripts.items():
        files.copy_atomic(source, data / name, expected_sha256=files.digest(source))

    provenance["gene_identifiers"] = {"source": files.identity(gene_identifiers), **mapping}
    provenance["fixed_resources"] = "HGNC identifiers only; engine-pinned transcripts and bundled variant background frequencies."

    return Snapshot(data, variants, clinvar, provenance)


def _genome(archive, identifier, destination):
    expected = [identifier + "_variants.mv.db", identifier + "_clinvar.mv.db"]

    with ZipFile(archive) as source:
        members = [item.filename for item in source.infolist() if Path(item.filename).name in expected]

    if len(members) != 2 or {Path(name).name for name in members} != set(expected):
        raise ValueError("Genome archive must contain exactly one variants and one ClinVar store")

    archives.extract(archive, destination, selected=members)
    paths = {Path(name).name: destination / name for name in members}

    return paths[expected[0]], paths[expected[1]]
