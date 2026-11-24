"""Verify native-consumed signed phenotypes against an independent native audit."""

from collections import Counter
import json
from common import files
from patients import phenotypes
from .. import operations


def prepare(patients, snapshot, engine, settings, directory):
    with operations.workspace(directory, "phenotype-audit-") as work:
        queries = []
        for patient in patients:
            positive, negative = phenotypes.signed(patient)
            fields = (patient.patient_id, ",".join(positive), ",".join(negative),
                      "UNKNOWN" if patient.sex == "UNKNOWN_SEX" else patient.sex)
            if any("\t" in value or "\n" in value or "\r" in value for value in fields):
                raise ValueError("Invalid phenotype-audit query field")
            queries.append("\t".join(fields))
        source, target = work / "queries.tsv", work / "expected.jsonl"
        source.write_text("\n".join(queries) + "\n", encoding="utf-8")
        log = operations.execute(["java", "-Xmx1g", "-cp", engine.classpath, "PhenotypeAudit",
                                  snapshot.directory / "hp.json", settings["validation_policy"], source, target],
                                 work / "native.log", timeout=300)
        rows = [json.loads(line) for line in target.read_text(encoding="utf-8").splitlines()]
        result = {row["patient_id"]: row for row in rows}
        if (len(result) != len(patients) or len(rows) != len(patients)
                or set(result) != {p.patient_id for p in patients}
                or "PHENOTYPE_AUDIT_COMPLETE\t" + str(len(patients)) not in log):
            raise ValueError("Native phenotype audit did not cover exactly the requested patients")
        ontology_hash = files.digest(snapshot.directory / "hp.json")
        for row in result.values():
            row["ontology_sha256"] = ontology_hash
        return result


def validate(patient, expected, actual, policy):
    report = phenotypes.evidence(patient, uses_negatives=True,
        reason="LIRICAL 2.4.1 observed/negated CLI inputs and native sanitizer")
    if (expected["patient_id"] != patient.patient_id or expected["validation_policy"] != policy
            or expected["source_observed"] != report["source_observed_hpo_ids"]
            or expected["source_excluded"] != report["source_excluded_hpo_ids"]):
        raise ValueError("Phenotype expectation belongs to a different signed input or policy")
    # Review note: Lenient sanitation does not permit silent sign loss
    # LENIENT may retain native warnings (for example unavailable old terms),
    # but native errors remain errors. Compare the actual signed fields with an
    # independent invocation of the same native sanitizer, not the raw term count.
    if expected["has_errors"] or (policy == "STRICT" and expected["has_warnings"]):
        raise ValueError("Native phenotype sanitizer rejects the intended input: " + str(expected["issues"]))
    # Compare exact native TermId encodings, including multiplicities after alias mapping.
    for field in ("observedPhenotypicFeatures", "excludedPhenotypicFeatures"):
        wanted = expected["native_analysis_data"][field]
        if field not in actual or not isinstance(actual[field], list):
            raise ValueError("Native output omits signed phenotype field: " + field)
        key = lambda term: json.dumps(term, sort_keys=True)
        if Counter(map(key, wanted)) != Counter(map(key, actual[field])):
            raise ValueError("Native-consumed phenotype signs/terms differ from intended input: " + field)
    return {**report, "native_expected": expected, "native_consumed": {
        field: actual[field] for field in ("observedPhenotypicFeatures", "excludedPhenotypicFeatures")},
        "validation": "Native-consumed signed terms equal independently sanitized intended inputs"}
