"""Execute one case without receiving its causal-gene truth; own every output."""

import json
import re
import tempfile
from pathlib import Path

from common import files
from patients import phenotypes, sex
from ..adapters import analysis, java
from ..dataset_inspection import engine_output


def run(patient, normalized, engine, analysis_path, directory):
    sign_report = phenotype_evidence(patient)
    directory = Path(directory)
    directory.mkdir(parents=True, exist_ok=True)

    with tempfile.TemporaryDirectory(prefix="patient-", dir=directory) as temporary:
        work = Path(temporary)
        workspace = {"work": work, "reports": work}
        properties = work / "application.properties"
        properties.write_text(analysis.properties(normalized), encoding="utf-8", newline="\n")
        sample = work / "sample.json"
        # Review note: Explicitly record an observed-only native interface
        # The pinned Exomiser Sample interface accepts observed hpoIds. Negatives
        # are preserved in sign_report as unsupported inputs; never reinterpret them
        # as observed terms or claim that this arm used signed LIRICAL-style inputs.
        files.write_json(sample, {"genomeAssembly": patient.assembly, "vcf": str(patient.vcf), "proband": "PATIENT",
                                  "sex": sex.exomiser(patient.sex), "hpoIds": list(patient.hpo_ids)})
        output = work / "output.json"
        files.write_json(output, {"outputContributingVariantsOnly": False, "numGenes": 0,
                                  "minExomiserGeneScore": 0.0, "outputFormats": ["JSON"]})
        arguments = [engine["runtime"]["identity"]["java"], "-Xmx8g",
                     "-Dspring.config.location=" + properties.resolve().as_uri(),
                     "-jar", str(engine["runtime"]["jar"]), "analyse", "--sample", str(sample),
                     "--analysis", str(analysis_path), "--output", str(output), "--output-format", "JSON",
                     "--output-directory", str(work), "--output-filename", "patient"]

        try:
            execution = java.execute(arguments, workspace, "analysis", cwd=work)
            log = Path(execution["log"]).read_text(encoding="utf-8")
            candidates, filtered_variants = read(work / "patient.jsonl", log)

        except Exception as error:
            log_path = work / "analysis.log"
            tail = log_path.read_text(encoding="utf-8")[-3000:] if log_path.exists() else ""
            raise RuntimeError(str(error) + "\nNative log tail:\n" + tail) from error

        return candidates, {"phenotype_input": sign_report, "seconds": execution["seconds"], "exit": execution["exit"],
                            "input_sha256": patient.sha256, "sample_sha256": files.digest(sample),
                            "analysis_sha256": files.digest(analysis_path), "properties_sha256": files.digest(properties),
                            "output_sha256": files.digest(work / "patient.jsonl"),
                            "log_sha256": files.digest(Path(execution["log"])),
                            "filtered_variants": filtered_variants, "logged_gene_count": len(candidates),
                            "output_validation": "every gene decoded; count matched log; no logged ERROR"}


def phenotype_evidence(patient):
    return phenotypes.evidence(patient, uses_negatives=False,
        reason="Exomiser 15.1.0 Sample has observed hpoIds only; its native phenopacket converter filters negated features")


def read(path, log):
    if re.search(r"^.*\sERROR\s.*$", log, re.MULTILINE):
        raise ValueError("Native execution logged ERROR despite its exit status")

    counts = re.findall(r"Analysed sample (\S+) with (\d+) genes containing (\d+) filtered variants", log)

    if len(counts) != 1 or counts[0][0] != "PATIENT":
        raise ValueError("Native output did not identify exactly the requested proband")

    candidates = []
    seen = set()

    with path.open(encoding="utf-8") as stream:
        for line in stream:
            if not line.strip():
                continue

            gene, problem = engine_output.decode(line)

            if problem:
                raise ValueError("Invalid native gene: " + problem)

            raw = json.loads(line)
            identifier = raw.get("geneIdentifier", {})
            stable = {"hgnc_id": identifier.get("hgncId", ""), "entrez_id": gene.entrez_id, "ensembl_id": gene.ensembl_id}

            if not any(stable.values()) or any(not isinstance(value, str) for value in stable.values()):
                raise ValueError("Native output lacks usable stable gene identifiers")

            if gene.identity in seen:
                raise ValueError("Duplicate gene in native output")

            seen.add(gene.identity)
            candidates.append({"id": gene.identity, "identifiers": stable, "score": gene.combined, "audit_native_records": [raw]})

    if len(candidates) != int(counts[0][1]):
        raise ValueError("Native output is truncated or its gene count disagrees with the log")

    return candidates, int(counts[0][2])
