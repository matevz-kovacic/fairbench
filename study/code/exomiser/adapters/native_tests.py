"""
Unit: exomiser.adapters.native_tests
Layer: Adapter
Purpose: Prepare reproducible native integration cases and validate their outputs.
Contract: Use verified hg38 fixture or the distribution's hg19 sample. Explicit
          component versions and files; full JSONL validation; no rank thresholds.
"""

import hashlib
import json
import re
from pathlib import Path

import yaml

from ..dataset_inspection import engine_output
from .analysis import properties as _properties


def prepare(normalized, engine, workspace):
    root = engine["runtime"]["root"]
    assembly = normalized["interval"]["assembly"]
    reports = workspace["reports"]
    sample = _sample(assembly, root, engine.get('integration_sample'))
    analysis = root / "examples" / "preset-exome-analysis.yml"
    phenotype_analysis = root / "examples" / "preset-phenotype-only-analysis.yml"
    properties = reports / "application.properties"
    properties.write_text(_properties(normalized), encoding="utf-8", newline="\n")
    jobs = []

    for name, configuration in (("combined", analysis), ("phenotype", phenotype_analysis)):
        query = dict(sample)

        if name == "phenotype":
            query.pop("vcf", None)
            query.pop("ped", None)

        query_path = reports / (name + ".sample.json")
        query_path.write_text(json.dumps(query, indent=2) + "\n", encoding="utf-8")
        arguments = [engine["runtime"]["identity"]["java"], "-Xmx8g",
            "-Dspring.config.location=" + properties.resolve().as_uri(),
            "-jar", str(engine["runtime"]["jar"]), "analyse", "--sample", str(query_path),
            "--analysis", str(configuration), "--output-format", "JSON", "--output-directory", str(reports),
            "--output-filename", name]
        jobs.append({"name": name, "arguments": arguments, "proband": query["proband"], "sample_sha256": _hash(query_path),
                     "analysis_sha256": _hash(configuration), "properties_sha256": _hash(properties),
                     "vcf_sha256": _hash(Path(sample["vcf"])) if name == "combined" else None})

    return jobs


def validate(job, execution, workspace):
    path = workspace["reports"] / (job["name"] + ".jsonl")

    with path.open(encoding="utf-8") as stream:
        genes, problems = engine_output.read(stream)

    if problems:
        raise ValueError({"code": "native_output_invalid", "context": {"problems": list(problems[:10])}})

    text = Path(execution["log"]).read_text(encoding="utf-8")
    errors = re.findall(r"^.*\sERROR\s.*$", text, re.MULTILINE)
    if errors:
        raise ValueError({"code": "native_logged_error", "context": {"errors": errors[:5]}})
    counts = re.findall(r"Analysed sample (\S+) with (\d+) genes containing (\d+) filtered variants", text)

    if len(counts) != 1 or counts[0][0] != job["proband"] or int(counts[0][1]) != len(genes):
        raise ValueError({"code": "native_output_incomplete", "context": {"log_counts": counts, "output_genes": len(genes)}})

    return {"name": job["name"], "genes": len(genes), "filtered_variants": int(counts[0][2]),
            "output_sha256": _hash(path), "sample_sha256": job["sample_sha256"],
            "vcf_sha256": job["vcf_sha256"], "analysis_sha256": job["analysis_sha256"],
            "properties_sha256": job["properties_sha256"], **execution}


def _sample(assembly, engine_root, prepared=None):
    if assembly == "hg38":
        # The code-only release cannot ship the former patient VCF fixture.
        # Use a newly prepared, hash-bound input, chosen without looking at
        # ranking results. This tests engine integration, never an accuracy
        # threshold, and does not change any measured patient input.
        if prepared is None or _hash(Path(prepared['sample']['vcf'])) != prepared['vcf_sha256']:
            raise ValueError('Fresh hash-verified integration input required')
        if prepared['sample']['genomeAssembly'] != assembly:
            raise ValueError('Integration sample assembly mismatch')
        return dict(prepared['sample'])

    if assembly == "hg19":
        template = engine_root / "examples" / "NA19722_252900_AR_SGSH_1_NONSYNONYMOUS.yml"
        sample = yaml.safe_load(template.read_text())["sample"]
        sample["vcf"] = str((engine_root / sample["vcf"]).resolve())

        return sample

    raise ValueError("No integration fixture for assembly " + assembly)


def _hash(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()
