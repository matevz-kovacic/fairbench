"""Run LIRICAL on phenotype and genotype inputs; own and delete every native output."""

from common import files
from patients import phenotypes, sex
from .. import operations
from . import input_audit, output


def run(patient, snapshot, engine, settings, directory, *, cancel=None, phenotype_expectation=None):
    if patient.assembly != "hg38" or files.digest(patient.vcf) != patient.sha256:
        raise ValueError("Unsupported assembly or changed prepared patient input")

    with operations.workspace(directory, "patient-") as work:
        arguments = command(patient, snapshot, engine, settings, work)
        log = operations.execute(arguments, work / "native.log", timeout=settings["timeout_seconds"], cancel=cancel)
        path = work / "result.json"
        candidates, diagnostics = output.read(path, engine.version)

        if phenotype_expectation is None:
            phenotype_expectation = input_audit.prepare([patient], snapshot, engine, settings, work)[patient.patient_id]
        diagnostics["phenotype_input"] = input_audit.validate(
            patient, phenotype_expectation, diagnostics["native_inputs"], settings["validation_policy"])

        if "Writing out the results" not in log:
            raise ValueError("Native LIRICAL execution did not reach output publication")

        diagnostics.update(input_sha256=patient.sha256, output_sha256=files.digest(path),
                           warnings=[line for line in log.splitlines() if " WARN " in line])

        return candidates, diagnostics


def command(patient, snapshot, engine, settings, directory):
    native_sex = sex.lirical(patient.sex)
    positive, negative = phenotypes.signed(patient)

    arguments = ["java", "-Xmx" + str(settings["java_memory_gb"]) + "g", "-jar", str(engine.jar), "prioritize",
            "--data", str(snapshot.directory), "--assembly", patient.assembly,
            "--exomiser-hg38-variants", str(snapshot.variants), "--exomiser-hg38-clinvar", str(snapshot.clinvar),
            "--vcf", str(patient.vcf), "--sample-id", "PATIENT", "--sex", native_sex,
            "--observed-phenotypes", ",".join(positive), "--transcript-db", settings["transcripts"],
            "--parallelism", str(settings["parallelism"]), "--validation-policy", settings["validation_policy"],
            "--output-format", "json", "--output-directory", str(directory), "--prefix", "result"]
    # Review note: Pass absent phenotypes through the native CLI
    # Absent terms have their own native option; mixing them into the observed
    # list changes the question. An empty list needs no option. input_audit then
    # checks what LIRICAL actually consumed after its dated-ontology sanitizer.
    if negative:
        arguments += ["--negated-phenotypes", ",".join(negative)]
    return arguments
