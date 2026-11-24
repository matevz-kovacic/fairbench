"""Run bounded native batches with one initialized engine per snapshot batch."""

import json
from pathlib import Path
import re
import shutil
import tempfile

from common import files
from patients import sex
from ..adapters import analysis, java
from . import native, source_evidence


SIZE = 32
COUNTS = re.compile(r"Analysed sample (\S+) with (\d+) genes containing (\d+) filtered variants")


class NativeBatchError(RuntimeError):
    """Native execution/output failed; distinct from caller scoring/storage bugs."""


def run(patients, normalized, engine, analysis_path, directory, consume, *, cancel=None):
    """Validate the whole native execution before publishing its individual cases.

    Only patient inputs enter the native command. The caller owns truth-based
    ranking and the result store. Scratch is bounded by SIZE and each parsed
    output is removed immediately after its result has been consumed.
    """
    if not patients or len(patients) > SIZE:
        raise ValueError("Native batch must contain between one and " + str(SIZE) + " cases")
    directory = Path(directory)
    directory.mkdir(parents=True, exist_ok=True)

    with tempfile.TemporaryDirectory(prefix="batch-", dir=directory) as temporary:
        work = Path(temporary)
        properties = work / "application.properties"
        properties.write_text(analysis.properties(normalized), encoding="utf-8", newline="\n")
        shutil.copyfile(analysis_path, work / "analysis.yml")
        files.write_json(work / "output.json", {"outputContributingVariantsOnly": False, "numGenes": 0,
                                               "minExomiserGeneScore": 0.0, "outputFormats": ["JSON"]})
        commands = []
        samples = []
        for index, patient in enumerate(patients):
            native.phenotype_evidence(patient)
            sample = work / "inputs" / (str(index) + ".json")
            files.write_json(sample, {"genomeAssembly": patient.assembly, "vcf": str(patient.vcf),
                                      "proband": "PATIENT", "sex": sex.exomiser(patient.sex), "hpoIds": list(patient.hpo_ids)})
            samples.append(sample)
            commands.append("--sample inputs/" + str(index) + ".json --analysis analysis.yml "
                            "--output output.json --output-format JSON --output-directory outputs "
                            "--output-filename case-" + str(index))
        batch_file = work / "batch.txt"
        batch_file.write_text("\n".join(commands) + "\n", encoding="utf-8", newline="\n")
        arguments = [engine["runtime"]["identity"]["java"], "-Xmx8g",
                     "-Dspring.config.location=" + properties.resolve().as_uri(),
                     "-jar", str(engine["runtime"]["jar"]), "batch", "batch.txt"]
        workspace = {"work": work, "reports": work, "cancel": cancel}

        try:
            execution = java.execute(arguments, workspace, "batch-analysis", cwd=work)
            log_path = Path(execution["log"])
            log = log_path.read_text(encoding="utf-8")
            counts = _validate(work, log, len(patients))
        except Exception as error:
            log_path = work / "batch-analysis.log"
            tail = log_path.read_text(encoding="utf-8")[-3000:] if log_path.exists() else ""
            raise NativeBatchError(str(error) + "\nNative batch log tail:\n" + tail) from error

        shared = {"execution_mode": "native_batch", "batch_size": len(patients),
                  "batch_seconds": execution["seconds"], "exit": execution["exit"],
                  "analysis_sha256": files.digest(work / "analysis.yml"),
                  "properties_sha256": files.digest(properties), "batch_sha256": files.digest(batch_file),
                  "log_sha256": files.digest(log_path)}
        for index, patient in enumerate(patients):
            output = work / "outputs" / ("case-" + str(index) + ".jsonl")
            # Associate the ordered command with its native completion record.
            count = counts[index]
            try:
                candidates, filtered = native.read(output, count.group(0))
            except Exception as error:
                raise NativeBatchError("Invalid native output for batch case " + str(index) + ": " + str(error)) from error
            diagnostics = {**shared, "phenotype_input": native.phenotype_evidence(patient),
                           "batch_index": index, "input_sha256": patient.sha256,
                           "sample_sha256": files.digest(samples[index]), "output_sha256": files.digest(output),
                           "filtered_variants": filtered, "logged_gene_count": len(candidates),
                           "output_validation": "every gene decoded; count matched ordered native log; no logged ERROR"}
            audit = source_evidence.collect(patient.patient_id, output)
            if audit is not None:
                diagnostics['source_cohort_gene_audit'] = audit
            consume(index, candidates, diagnostics)
            files.delete_file(output)


def _validate(work, log, count):
    if re.search(r"^.*\sERROR\s.*$", log, re.MULTILINE):
        raise ValueError("Native batch logged ERROR despite its exit status")
    records = list(COUNTS.finditer(log))
    if len(records) != count or any(row.group(1) != "PATIENT" for row in records):
        raise ValueError("Native batch did not identify exactly the requested probands")
    expected = {"case-" + str(index) + ".jsonl" for index in range(count)}
    actual = {path.name for path in (work / "outputs").glob("*.jsonl")}
    if actual != expected:
        raise ValueError("Native batch did not return exactly the requested output files")
    return records
