"""Map native diagnosis results to unique genes without consulting patient truth."""

import json
import math
import re


def read(path, version):
    value = json.loads(path.read_text(encoding="utf-8"), object_pairs_hook=_unique)
    metadata = value["analysisMetadata"]

    if metadata["liricalVersion"] != version or metadata["isGlobalAnalysisMode"] is not False:
        raise ValueError("Native output does not match the frozen LIRICAL analysis")

    if value["analysisData"]["sampleId"] != "PATIENT" or metadata["sampleName"] != "PATIENT":
        raise ValueError("Native output belongs to a different VCF sample")

    candidates = aggregate(value["analysisResults"])

    return candidates, {"native_metadata": metadata, "native_inputs": value["analysisData"],
                        "diagnoses": len(value["analysisResults"]),
                        "aggregation": "Maximum native post-test probability per reported NCBI gene; competition ranks."}


def aggregate(results):
    if not isinstance(results, list):
        raise ValueError("Native results must be a diagnosis array")

    genes, diseases, audit_records = {}, set(), {}

    for row in results:
        disease = row["diseaseId"]

        if disease in diseases:
            raise ValueError("Duplicate native diagnosis")

        diseases.add(disease)
        score = row["posttestProbability"]

        if type(score) not in (int, float) or not math.isfinite(score) or not 0 <= score <= 1:
            raise ValueError("Invalid native posterior probability")

        genotype = row.get("genotypeLR")

        if genotype is None:
            continue

        identifier = genotype["geneId"]["id"]

        if not re.fullmatch(r"NCBIGene:[1-9][0-9]*", identifier):
            raise ValueError("Unrecognized native gene identifier")

        genes[identifier] = max(score, genes.get(identifier, score))
        audit_records.setdefault(identifier, []).append(row)

    return [{"id": identifier, "score": score, "identifiers": {"entrez_id": identifier.split(":")[1]}, "audit_native_records": audit_records[identifier]}
            for identifier, score in sorted(genes.items())]


def _unique(pairs):
    result = {}

    for name, value in pairs:
        if name in result:
            raise ValueError("Duplicate native JSON field: " + name)

        result[name] = value

    return result
