"""Lazy, idempotent preparation of one patient's frozen simulated exome.

Only this module creates its temporary VCFs, and its TemporaryDirectory removes
them on success, failure and interruption. Final input and receipt are published
atomically; a missing receipt causes reconstruction, never unverified reuse.
"""

import hashlib
import subprocess
import tempfile
from pathlib import Path

from common import files
from . import backgrounds, phenotypes, variants
from .models import PatientInput, UnsupportedPatient


def prepare_input(handle, patient, *, runtime=None):
    if patient["exclusion"]:
        raise UnsupportedPatient(patient["exclusion"])

    key = hashlib.sha256(patient["patient_id"].encode()).hexdigest()
    directory = handle.directory / "inputs" / key
    destination = directory / "patient.vcf"
    manifest = directory / "manifest.json"

    if manifest.exists():
        saved = files.read_json(manifest)

        if saved["source_sha256"] != patient["source_sha256"] or files.digest(destination) != saved["vcf_sha256"]:
            raise ValueError("Frozen patient input changed: " + patient["patient_id"])

        return _handle(patient, destination, manifest, saved)

    directory.mkdir(parents=True, exist_ok=True)
    active = runtime.local if runtime is not None else handle
    scratch = runtime.directory if runtime is not None else directory

    with tempfile.TemporaryDirectory(prefix="prepare-", dir=scratch) as temporary:
        work = Path(temporary)
        causal = work / "causal.vcf"
        _write(causal, patient["variants"], active.reference)
        normalized = work / "causal.normalized.vcf"
        version = _normalize(active, causal, normalized)
        spikes = _read(normalized)
        _check_spikes(spikes)
        refusals = []
        inventory = runtime.inventory if runtime is not None else None

        for donor in backgrounds.donors(active, patient, inventory=inventory):
            try:
                background = backgrounds.certified(active, donor, inventory=inventory)
                rows = _read(background)

                # Review note: Do not overwrite an incidental background allele
                # A collision rejects this donor instead of replacing its allele to make
                # the causal spike fit. Presence of the spike in the prepared VCF still does
                # not guarantee that a diagnostic tool will retain it after filtering.
                if _collides(rows, spikes):
                    raise UnsupportedPatient("patient_background_position_collision")

                merged = work / "merged.vcf"
                _write(merged, rows + spikes, active.reference)
                final = work / "normalized.vcf"
                _normalize(active, merged, final)
                checked = _read(final)
                _verify(checked, spikes, len(rows))

            except UnsupportedPatient as error:
                refusals.append({"donor": donor["case_id"], "reason": str(error)})
                continue

            files.copy_atomic(final, destination, expected_sha256=files.digest(final))
            receipt = {"patient_id": patient["patient_id"], "source_sha256": patient["source_sha256"],
                       "vcf_sha256": files.digest(destination), "background": donor,
                       "background_sha256": files.digest(background), "causal_variants": spikes,
                       "background_rows": len(rows), "total_rows": len(checked),
                       "normalizer": version, "reference_validation": "all REF alleles matched",
                       "refused_backgrounds": refusals, "input_kind": "simulated_exome"}
            files.write_json(manifest, receipt)

            return _handle(patient, destination, manifest, receipt)

    raise UnsupportedPatient("no_compatible_certified_background: " + str(refusals[:5]))


def read_input(handle, patient):
    """Read a published input; measurement never creates or repairs shared files."""
    record = handle.entries.get(patient["patient_id"])

    if record is None or record["source_sha256"] != patient["source_sha256"]:
        raise ValueError("Patient is absent from the completed input preparation: " + patient["patient_id"])

    if record["status"] == "unavailable":
        raise UnsupportedPatient(record["reason"])

    key = hashlib.sha256(patient["patient_id"].encode()).hexdigest()
    directory = handle.directory / "inputs" / key
    path = directory / "patient.vcf"

    if not path.is_file() or path.stat().st_size != record["bytes"]:
        raise ValueError("Prepared patient input is missing or changed: " + patient["patient_id"])

    return _handle(patient, path, directory / "manifest.json", record)


def _normalize(handle, source, destination):
    prefix = list(handle.normalizer)
    command = prefix + ["norm", "--no-version", "-f", _argument(handle.reference, prefix), "-c", "e", "-Ov", "-o",
                        _argument(destination, prefix), _argument(source, prefix)]
    result = subprocess.run(command, capture_output=True, text=True, timeout=300)

    if result.returncode:
        if "Reference allele mismatch" in result.stderr:
            raise UnsupportedPatient("reference_allele_mismatch: " + result.stderr[-600:])

        raise RuntimeError("Patient VCF normalization failed: " + result.stderr[-1200:])

    version = subprocess.run(prefix + ["--version"], capture_output=True, text=True, timeout=30, check=True)

    return version.stdout.splitlines()[:2]


def _argument(path, prefix):
    resolved = Path(path).resolve()

    if Path(prefix[0]).stem.lower() == "wsl":
        if not resolved.drive or len(resolved.drive) != 2:
            raise ValueError("WSL normalizer requires a drive-qualified Windows path")

        return "/mnt/" + resolved.drive[0].lower() + resolved.as_posix()[2:]

    return str(resolved)


def _read(path):
    rows = []

    with Path(path).open(encoding="utf-8") as stream:
        for line in stream:
            if line.startswith("#"):
                continue

            columns = line.rstrip("\r\n").split("\t")

            if len(columns) != 10 or columns[8] != "GT":
                raise UnsupportedPatient("input_vcf_requires_one_gt_sample")

            rows.append({"chrom": variants.chromosome(columns[0]), "pos": int(columns[1]),
                         "ref": columns[3], "alt": columns[4], "gt": columns[9]})

    return rows


def _write(path, rows, reference):
    with Path(str(reference) + ".fai").open() as index:
        contigs = [line.split("\t")[:2] for line in index]

    present = {row["chrom"] for row in rows}

    with path.open("w", encoding="utf-8", newline="\n") as output:
        output.write("##fileformat=VCFv4.2\n##reference=GRCh38\n")

        for name, length in contigs:
            if name in present:
                output.write(f"##contig=<ID={name},length={length}>\n")

        output.write('##FORMAT=<ID=GT,Number=1,Type=String,Description="Genotype">\n')
        output.write("#CHROM\tPOS\tID\tREF\tALT\tQUAL\tFILTER\tINFO\tFORMAT\tPATIENT\n")

        for row in sorted(rows, key=lambda item: variants.order((item["chrom"], item["pos"], item["ref"], item["alt"]))):
            output.write("\t".join((row["chrom"], str(row["pos"]), ".", row["ref"], row["alt"], ".", "PASS", ".", "GT", row["gt"])) + "\n")


def _check_spikes(rows):
    if len({(row["chrom"], row["pos"]) for row in rows}) != len(rows):
        raise UnsupportedPatient("causal_alleles_collide_after_normalization")


def _collides(background, spikes):
    positions = {(row["chrom"], row["pos"]) for row in spikes}

    return any((row["chrom"], row["pos"]) in positions for row in background)


def _verify(rows, spikes, background_count):
    if len(rows) != background_count + len(spikes):
        raise ValueError("VCF normalization changed the record count")

    spike_positions = {(row["chrom"], row["pos"]) for row in spikes}
    recovered = [row for row in rows if (row["chrom"], row["pos"]) in spike_positions]

    if sorted(map(_key, recovered)) != sorted(map(_key, spikes)):
        raise UnsupportedPatient("background_collides_after_normalization")

    if len(set(map(_key, rows))) != len(rows):
        raise UnsupportedPatient("duplicate_background_variants_after_normalization")


def _key(row):
    return tuple(row[key] for key in ("chrom", "pos", "ref", "alt", "gt"))


def _handle(patient, path, manifest, receipt):
    positive, negative = phenotypes.signed(patient)
    return PatientInput(patient["patient_id"], patient["assembly"], patient["sex"], tuple(patient["hpo_ids"]),
                        path.resolve(), manifest, receipt["vcf_sha256"], tuple(negative))
