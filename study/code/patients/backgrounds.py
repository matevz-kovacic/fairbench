"""Reconstruct benchmark backgrounds by removing only documented causal spikes.

Read archive members directly. Each spike must occur once, with its documented
genotype. All other rows survive byte-for-byte; no arbitrary patient's VCF is
treated as a clean background.
"""

import csv
import gzip
import hashlib
import io
import json
import tarfile
from dataclasses import dataclass

from common import files
from . import variants
from .models import UnsupportedPatient


@dataclass(frozen=True)
class Inventory:
    assignments: list[dict]
    packets: dict[str, dict]
    vcfs: dict[str, tarfile.TarInfo]


def inventory(handle):
    assignments = None
    packets = {}

    with tarfile.open(handle.backgrounds_repository) as archive:
        for item in archive:
            if not item.isfile():
                continue

            if item.name.endswith("/cohort/background_assignment.csv"):
                if assignments is not None:
                    raise ValueError("Duplicate background assignment table")

                with io.TextIOWrapper(archive.extractfile(item), encoding="utf-8") as stream:
                    assignments = list(csv.DictReader(stream))

            elif "/cohort/reference/" in item.name and item.name.endswith(".json"):
                identifier = item.name.rsplit("/", 1)[-1].removesuffix(".json")

                if identifier in packets:
                    raise ValueError("Duplicate background reference: " + identifier)

                with archive.extractfile(item) as stream:
                    packets[identifier] = json.load(stream)

    if assignments is None:
        raise ValueError("Missing background assignment table")

    vcfs = {}

    with tarfile.open(handle.backgrounds_vcfs) as archive:
        for item in archive:
            if not item.isfile() or not item.name.endswith(".vcf.gz"):
                continue

            identifier = item.name.rsplit("/", 1)[-1].removesuffix(".vcf.gz")

            if identifier in vcfs:
                raise ValueError("Duplicate background VCF: " + identifier)

            vcfs[identifier] = item

    return Inventory(assignments, packets, vcfs)


def donors(handle, patient, *, inventory=None):
    rows, available = ((inventory.assignments, inventory.vcfs) if inventory is not None else _assignments(handle))
    sex = patient["sex"].lower()
    candidates = [row for row in rows if row["case_id"] in available and (sex == "unknown_sex" or row["background_sex"] == sex)]

    # Review note: Outcome-independent background ordering
    # Hash ordering makes donor selection repeatable without consulting ranks.
    # Technical incompatibilities may advance to the next donor; this does not
    # create independent clinical genomes or eliminate reuse of backgrounds.
    return sorted(candidates, key=lambda row: hashlib.sha256((patient["patient_id"] + "\0" + row["case_id"]).encode()).hexdigest())


def _assignments(handle):
    with tarfile.open(handle.backgrounds_repository) as archive:
        member = _member(archive, "/cohort/background_assignment.csv")

        with io.TextIOWrapper(archive.extractfile(member), encoding="utf-8") as stream:
            rows = list(csv.DictReader(stream))

    with tarfile.open(handle.backgrounds_vcfs) as archive:
        available = {item.name.rsplit("/", 1)[-1].removesuffix(".vcf.gz") for item in archive if item.isfile() and item.name.endswith(".vcf.gz")}

    return rows, available


def certified(handle, donor, *, inventory=None):
    identifier = donor["case_id"]
    directory = handle.directory / "backgrounds"
    path = directory / (identifier + ".vcf")
    receipt = directory / (identifier + ".json")

    if receipt.exists():
        saved = files.read_json(receipt)

        if saved["donor"] != donor or files.digest(path) != saved["sha256"]:
            raise ValueError("Certified background changed: " + identifier)

        return path

    if inventory is not None:
        if identifier not in inventory.packets:
            raise ValueError("Missing background reference: " + identifier)

        packet = inventory.packets[identifier]

    else:
        with tarfile.open(handle.backgrounds_repository) as archive:
            packet = json.load(archive.extractfile(_member(archive, "/cohort/reference/" + identifier + ".json")))

    expected, _ = variants.causal_variants(packet)
    spikes = {(row["chrom"], row["pos"], row["ref"], row["alt"]): row["gt"] for row in expected}
    removed = []
    original = hashlib.sha256()
    kept = 0

    with tarfile.open(handle.backgrounds_vcfs) as archive, files.atomic_file(path) as temporary:
        member = inventory.vcfs[identifier] if inventory is not None else _member(archive, "/" + identifier + ".vcf.gz")

        with gzip.GzipFile(fileobj=archive.extractfile(member)) as source, temporary.open("wb") as output:
            for line in source:
                original.update(line)

                if line.startswith(b"#"):
                    output.write(line)
                    continue

                columns = line.decode("utf-8").rstrip("\r\n").split("\t")

                if len(columns) != 10 or columns[8] != "GT":
                    raise UnsupportedPatient("benchmark_background_format_unsupported")

                key = (variants.chromosome(columns[0]), int(columns[1]), columns[3], columns[4])

                if key in spikes:
                    if columns[9] != spikes[key] or key in removed:
                        raise UnsupportedPatient("benchmark_spike_genotype_or_multiplicity_mismatch")

                    removed.append(key)
                    continue

                kept += 1
                output.write(line)

        if set(removed) != set(spikes) or not kept:
            raise UnsupportedPatient("benchmark_documented_spikes_missing")

        # Read the published candidate again and independently reconstruct its
        # original body by reinserting the exact removed source rows in place.
        _verify_reconstruction(archive, member, temporary, spikes, original.hexdigest())

    files.write_json(receipt, {"donor": donor, "sha256": files.digest(path), "source_sha256": original.hexdigest(),
                               "removed": expected, "remaining_rows": kept, "roundtrip": "passed"})

    return path


def _verify_reconstruction(archive, member, path, spikes, expected_digest):
    digest = hashlib.sha256()

    with gzip.GzipFile(fileobj=archive.extractfile(member)) as original, path.open("rb") as cleaned:
        for source in original:
            remove = False

            if not source.startswith(b"#"):
                columns = source.decode().rstrip("\r\n").split("\t")
                key = (variants.chromosome(columns[0]), int(columns[1]), columns[3], columns[4])
                remove = key in spikes

            recovered = source if remove else cleaned.readline()

            if recovered != source:
                raise ValueError("Background reconstruction changed a non-spike row")

            digest.update(recovered)

        if cleaned.read(1) or digest.hexdigest() != expected_digest:
            raise ValueError("Background reconstruction did not reproduce the source")


def _member(archive, suffix):
    matches = [item for item in archive.getmembers() if item.isfile() and item.name.endswith(suffix)]

    if len(matches) != 1:
        raise ValueError("Expected exactly one archive member ending in " + suffix)

    return matches[0]
